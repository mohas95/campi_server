import os, json
import subprocess
import re
import glob

import depthai as dai
from camera.depthai_camera import DepthAICamera
from camera.v4l2_camera import V4l2Camera, is_supported_codec
from camera.pipelines import AVAILABLE_PIPELINES
from camera.pipelines.allCam import ALL_CAM_PIPELINE



def load_config_file(file_path):

    if os.path.exists(file_path):
        with open(file_path,"r") as f:
            config = json.load(f)
    else:
        print(f"{file_path} does not exist")
        config = {}
    
    return config


def save_camera_config(file_path, config):

    with open(file_path,"w") as f:
        json.dump(config, f, indent=4)


# Stream names per pipeline, per device: {dev_id: {pipeline_name: [stream, ...]}}.
# Finding them means opening the device, which takes seconds and is impossible while the
# device is in use, so it is done once per device and cached.
_PIPELINE_INFO_CACHE = {}


def get_pipelineinfo(dev_id, refresh=False):
    if not refresh and dev_id in _PIPELINE_INFO_CACHE:
        return _PIPELINE_INFO_CACHE[dev_id]

    pipeline_info={}

    # pipelines that declare a fixed set of streams don't need to be built to know them
    # (building can be slow, e.g. a neural network downloading its model)
    needs_build = {}
    for pipeline_name, pipeline_builder in AVAILABLE_PIPELINES.items():
        if isinstance(pipeline_builder.outputs, dict) and pipeline_builder.outputs:
            pipeline_info[pipeline_name] = list(pipeline_builder.outputs)
        else:
            needs_build[pipeline_name] = pipeline_builder
    if not needs_build:
        _PIPELINE_INFO_CACHE[dev_id] = pipeline_info
        return pipeline_info

    with dai.Device(dai.DeviceInfo(dev_id)) as device:
        # each pipeline is built into its own dai.Pipeline: two pipelines that use the same
        # camera socket would conflict if built into one
        for pipeline_name, pipeline_builder in needs_build.items():
            try:
                pipeline = dai.Pipeline(device)
                output_queues = pipeline_builder.build(pipeline, device)
                meta = pipeline_builder.get_output_meta(output_queues) or {}
                pipeline_info[pipeline_name] = meta.get("img_streams", [])
            except Exception as e:
                print(f"Could not inspect pipeline '{pipeline_name}' on {dev_id}: {e}")

    _PIPELINE_INFO_CACHE[dev_id] = pipeline_info
    return pipeline_info


def _parse_v4l2_settings(data):
    res = data.get("resolution")
    fps = data.get("fps")
    try:
        width, height = map(int, res.split("x")) if res else (None, None)
        fps = float(fps) if fps else None
    except (ValueError, AttributeError):
        raise ValueError(f"invalid resolution '{res}' or fps '{fps}' (expected e.g. 1280x720 and 30)")
    return data.get("codec"), width, height, fps


def check_configuration(data):
    """
    Validate a configuration (as sent to /configure) without touching any device: type,
    device_id, V4L2 settings, pipeline name, pipeline parameters / profile. Raises ValueError.
    Lets /configure reject a bad request *before* stopping the running camera.
    """
    if not isinstance(data, dict):
        raise ValueError("configuration must be a JSON object")
    if data.get("type") not in ("v4l2", "depthai"):
        raise ValueError("'type' must be 'v4l2' or 'depthai'")
    if not data.get("device_id"):
        raise ValueError("'device_id' is required")
    if data["type"] == "v4l2":
        codec, *_ = _parse_v4l2_settings(data)
        if not is_supported_codec(codec):
            raise ValueError(f"codec {codec} can't be decoded by OpenCV's V4L2 backend; use MJPG")
        if data.get("params") or data.get("profile"):
            raise ValueError("V4L2 cameras have no pipeline parameters")
        return
    builder = _pipeline_for(data.get("pipeline"))
    if data.get("params") is not None and not isinstance(data.get("params"), dict):
        raise ValueError("'params' must be a JSON object")
    builder.resolve_params(data.get("params"), data.get("profile"))


def _pipeline_for(pipeline_name):
    if not pipeline_name:
        return ALL_CAM_PIPELINE
    if pipeline_name not in AVAILABLE_PIPELINES:
        raise ValueError(f"unknown pipeline '{pipeline_name}' "
                         f"(available: {', '.join(AVAILABLE_PIPELINES) or 'none'})")
    return AVAILABLE_PIPELINES[pipeline_name]


def initialize_cameras(data):
    """
    Create and start the camera described by a configuration dict (as sent to /configure).
    Returns (camera, active_depthai_streams). Raises ValueError for a bad configuration and
    other exceptions if the camera cannot be opened.
    """
    check_configuration(data)

    active_depthai_streams = {}
    dev_id = data.get("device_id")
    camera_type = data.get("type")

    if not dev_id:
        raise ValueError("'device_id' is required")

    if camera_type =="v4l2":
        codec, width, height, fps = _parse_v4l2_settings(data)
        selected_camera = V4l2Camera(device= dev_id, codec = codec, width=width, height=height, fps = fps)

    elif camera_type == "depthai":

        pipeline_name = data.get("pipeline")
        selected_stream = data.get("output_stream")
        pipeline_builder = _pipeline_for(pipeline_name)

        pipeline_info=get_pipelineinfo(dev_id)

        effective_pipeline = pipeline_name or ALL_CAM_PIPELINE.name
        known_streams = pipeline_info.get(effective_pipeline)
        if selected_stream and known_streams and selected_stream not in known_streams:
            raise ValueError(f"pipeline '{effective_pipeline}' has no stream '{selected_stream}' "
                             f"(available: {', '.join(known_streams)})")

        selected_camera = DepthAICamera(device_id=dev_id, pipeline_builder=pipeline_builder,
                                        params=data.get("params"), profile=data.get("profile"))

        active_depthai_streams[dev_id] = {"dev":selected_camera,
                                            "selected_stream": selected_stream,
                                            "pipelines":pipeline_info}
    else:
        raise ValueError(f"'type' must be 'v4l2' or 'depthai', got {camera_type!r}")

    return selected_camera, active_depthai_streams


def validate_camera_config(config, available_devices):
    if not isinstance(config, dict):
        return False

    if "device_id" not in config or "type" not in config:
        return False

    dev_id = config["device_id"]
    camera_type = config["type"]

    dev_info = available_devices.get(dev_id)
    if not dev_info:
        return False

    if dev_info.get("type") != camera_type:
        return False

    if camera_type == "v4l2":
        codec = config.get("codec")
        resolution = config.get("resolution")
        fps = config.get("fps")

        if not codec or not resolution or fps is None:
            return False
        if not is_supported_codec(codec):
            return False

        for fmt in dev_info.get("formats", []):
            if fmt.get("codec") != codec:
                continue

            for res_info in fmt.get("resolutions", []):
                if res_info.get("resolution") != resolution:
                    continue

                available_fps = [float(x) for x in res_info.get("fps", [])]
                return float(fps) in available_fps

        return False

    if camera_type == "depthai":
        pipeline = config.get("pipeline")
        output_stream = config.get("output_stream")

        if not pipeline or not output_stream:
            return False

        pipelines = dev_info.get("pipelines", {})

        return (
            pipeline in pipelines
            and output_stream in pipelines[pipeline]
        )

    return False




def list_available_devices(skip_non_device=True, active_depthai_cameras = None):
    cameras = {}
    if skip_non_device:
        skip_keywords = ["pisp", "bcm2835", "hevc", "codec"]
    else:
        skip_keywords = []

    depthai_devices = dai.Device.getAllAvailableDevices()
    if active_depthai_cameras:
        for dev_id,active_cam_info in active_depthai_cameras.items():

            pipeline_info = active_cam_info.get("pipelines",{})

            cameras[dev_id] = {"device": f"DepthAICam",
                                "pipelines":pipeline_info,
                                "type": "depthai"
                                }


    # print(depthai_devices)
   
    for dev_info in depthai_devices:

        dev_id = dev_info.getDeviceId()

        try:
            pipeline_info=get_pipelineinfo(dev_id)
        except Exception as e:
            print(f"Could not open DepthAI device {dev_id}: {e}")
            continue

        cameras[dev_id] = {"device": f"DepthAICam",
                            "pipelines":pipeline_info,
                            "type": "depthai"
                            }
        

    for dev in glob.glob("/dev/video*"):
        try:
            # udevadm info
            result = subprocess.run(
                ["udevadm", "info", "--query=all", "--name", dev],
                capture_output=True, text=True, check=True
            )
            info = result.stdout.lower()

            # must be capture capable
            if "id_v4l_capabilities=:capture:" not in info:
                continue

            # skip known ISP/decoder/encoder nodes
            if any(skip in info for skip in skip_keywords):
                continue

            # find device model name
            model = None
            for line in result.stdout.splitlines():
                if line.strip().startswith("E: ID_MODEL="):
                    model = line.split("=", 1)[1]
                    break
                if line.strip().startswith("E: ID_V4L_PRODUCT="):
                    model = line.split("=", 1)[1]
                    break

            name = model or dev

            # query supported formats & resolutions
            fmt_result = subprocess.run(
                ["v4l2-ctl", "--device", dev, "--list-formats-ext"],
                capture_output=True, text=True
            )

            formats = []
            current_fmt = None
            current_res = None
            for line in fmt_result.stdout.splitlines():
                line = line.strip()
                # codec line
                m = re.match(r"\[\d+\]: '(\w+)' \((.*)\)", line)
                if m:
                    fourcc, desc = m.groups()
                    current_fmt = {"codec": fourcc, "desc": desc, "resolutions": []}
                    formats.append(current_fmt)
                    continue
                
                # resolution line
                if line.startswith("Size: Discrete"):
                    parts = line.split()
                    res = parts[2]  # e.g. "1920x1080"
                    current_res = {"resolution":res, "fps": []}
                    if current_fmt is not None:
                        current_fmt["resolutions"].append(current_res)
                    continue

                # fps line
                if line.startswith("Interval: Discrete") and current_res is not None:
                    fps_match = re.search(r"\(([\d\.]+)\s*fps\)", line)
                    if fps_match:
                        fps_val= float(fps_match.group(1))
                        current_res["fps"].append(fps_val)

            # only offer formats OpenCV can decode; list the others separately for reference
            cameras[dev] = {
                "device": name,
                "formats": [f for f in formats if is_supported_codec(f["codec"])],
                "unsupported_formats": [f["codec"] for f in formats if not is_supported_codec(f["codec"])],
                "type": "v4l2"
            }

        except subprocess.CalledProcessError:
            continue
    
    # print(cameras)
    return cameras