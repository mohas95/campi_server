"""
RGB + depth pipeline: colour image from the centre camera (CAM_A) and a depth map in
millimetres from the stereo pair (CAM_B/CAM_C), aligned pixel-for-pixel to the colour image
and captured at the same moment (dai.node.Sync).

Follows Luxonis' DepthAI v3 "Depth Align" example: RGB 1280x960 undistorted, stereo at 640x400
with extended disparity (shortest minimum distance), depth aligned to RGB with
StereoDepth.inputAlignTo on RVC2 (OAK-D, OAK-D Pro) or an ImageAlign node on RVC4.

Streams
    rgb    BGR uint8, 1280x960 (default)
    depth  uint16 millimetres, same size as rgb, aligned to it. 0 = no measurement.
Sync group
    rgbd   [rgb, depth] - returned together by /capture

Settings (see PARAMS) and two profiles:
    near (default)  stereo 640x400 + extended disparity: minimum distance about 20 cm on an
                    OAK-D Pro. Best for the plant rig; far surfaces get coarse/patchy.
    far             stereo 1280x800 + subpixel: minimum distance about 70 cm, finer depth steps
                    and better coverage at range (metres).
Anything closer than the minimum distance has no depth (0).
"""

from datetime import timedelta

import depthai as dai

from camera.pipeline_definition import PipelineDefinition
from camera.pipelines.sensor_utils import fit_to_sensor


MONO_SIZES = {"400p": (640, 400), "800p": (1280, 800)}


def build_rgbd(pipeline, device, rgb_size=(1280, 960), mono_resolution="400p", fps=10,
               extended_disparity=True, subpixel=False, left_right_check=True, ir_projector=0.0,
               depth_display_min_mm=150, depth_display_max_mm=1000, **_ignored):
    mono_size = MONO_SIZES[mono_resolution]
    cam_rgb = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    left = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_B)
    right = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_C)

    stereo = pipeline.create(dai.node.StereoDepth)
    stereo.setExtendedDisparity(extended_disparity)
    stereo.setSubpixel(subpixel)
    stereo.setLeftRightCheck(left_right_check)

    sync = pipeline.create(dai.node.Sync)
    sync.setSyncThreshold(timedelta(seconds=1 / (2 * fps)))     # half a frame period

    # colour sensors differ between OAK models (IMX378 4056x3040, OV9782 1280x800)
    rgb_size = fit_to_sensor(device, dai.CameraBoardSocket.CAM_A, rgb_size, label="rgb (CAM_A)")
    rgb_out = cam_rgb.requestOutput(size=tuple(rgb_size), fps=fps, enableUndistortion=True)
    left.requestOutput(size=tuple(mono_size), fps=fps).link(stereo.left)
    right.requestOutput(size=tuple(mono_size), fps=fps).link(stereo.right)

    rgb_out.link(sync.inputs["rgb"])
    if device.getPlatform() == dai.Platform.RVC4:
        align = pipeline.create(dai.node.ImageAlign)
        stereo.depth.link(align.input)
        rgb_out.link(align.inputAlignTo)
        align.outputAligned.link(sync.inputs["depth"])
    else:
        stereo.depth.link(sync.inputs["depth"])
        rgb_out.link(stereo.inputAlignTo)

    if ir_projector:
        # active stereo: the IR dot pattern gives the stereo pair texture to match on plain
        # surfaces (e.g. a light board). 0..1
        try:
            device.setIrLaserDotProjectorIntensity(float(ir_projector))
        except Exception as e:
            print(f"[rgbd] could not set IR projector: {e}")

    return {
        "sync": sync.out.createOutputQueue(),
        "_settings": {"rgb_size": tuple(rgb_size), "fps": fps, "mono_size": tuple(mono_size),
                      "depth_range_mm": (depth_display_min_mm, depth_display_max_mm)},
    }


def rgbd_transform(output_queues):
    group = output_queues["sync"].tryGet()
    if group is None:
        return None
    rgb = group["rgb"]
    depth = group["depth"]
    return {
        "img_out": {"rgb": rgb.getCvFrame(), "depth": depth.getFrame()},
        "timestamps": {"rgb": rgb.getTimestamp().total_seconds(),
                       "depth": depth.getTimestamp().total_seconds()},
    }


def rgbd_outputs(output_queues, params=None):
    s = (output_queues or {}).get("_settings", {})
    w, h = s.get("rgb_size", (1280, 960))
    lo, hi = s.get("depth_range_mm", (150, 1000))
    if params:      # live parameters (display range) override what the pipeline was built with
        lo = params.get("depth_display_min_mm", lo)
        hi = params.get("depth_display_max_mm", hi)
    return {
        "rgb": {"kind": "color", "dtype": "uint8", "channels": 3, "width": w, "height": h,
                "calibration": "CAM_A", "undistorted": True,
                "description": "colour image (BGR)"},
        "depth": {"kind": "depth", "dtype": "uint16", "channels": 1, "width": w, "height": h,
                  "units": "mm", "range": [lo, hi], "aligned_to": "rgb", "calibration": "CAM_A",
                  "description": "distance from the camera along its optical axis, aligned "
                                 "to rgb; 0 = no measurement"},
    }


PARAMS = {
    "rgb_size": {"type": "size", "default": "1280x960", "choices": ["640x480", "1280x960"],
                 "group": "Image", "description": "colour image size; depth is aligned to it"},
    "fps": {"type": "int", "default": 10, "min": 1, "max": 30, "group": "Image",
            "description": "frames per second"},
    "mono_resolution": {"type": "choice", "default": "400p", "choices": ["400p", "800p"],
                        "group": "Depth",
                        "description": "stereo camera resolution: 400p reaches closer (min ~20 cm with "
                                       "extended disparity), 800p is finer at range (min ~70 cm)"},
    "extended_disparity": {"type": "bool", "default": True, "group": "Depth",
                           "description": "halves the minimum distance"},
    "subpixel": {"type": "bool", "default": False, "group": "Depth",
                 "description": "finer depth steps, better at long range"},
    "left_right_check": {"type": "bool", "default": True, "group": "Depth",
                         "description": "removes wrong matches at object edges"},
    "ir_projector": {"type": "float", "default": 0.0, "min": 0.0, "max": 1.0, "group": "Depth",
                     "description": "IR dot projector intensity (OAK-D Pro): texture for plain "
                                    "surfaces; 0 = off"},
    "depth_display_min_mm": {"type": "int", "default": 150, "min": 0, "max": 20000, "live": True,
                             "group": "Display",
                             "description": "near end of the depth colour scale (red)"},
    "depth_display_max_mm": {"type": "int", "default": 1000, "min": 1, "max": 20000, "live": True,
                             "group": "Display",
                             "description": "far end of the depth colour scale (blue)"},
}

PROFILES = {
    "near": {"mono_resolution": "400p", "extended_disparity": True, "subpixel": False,
             "depth_display_min_mm": 150, "depth_display_max_mm": 1000},
    "far": {"mono_resolution": "800p", "extended_disparity": False, "subpixel": True,
            "depth_display_min_mm": 500, "depth_display_max_mm": 6000},
}


RGBD_PIPELINE = PipelineDefinition(
    name="rgbd",
    description="colour + aligned depth (mm), synchronised",
    build_fn=build_rgbd,
    runtime_transform_fn=rgbd_transform,
    outputs=rgbd_outputs,
    sync_groups={"rgbd": ["rgb", "depth"]},
    params=PARAMS,
    profiles=PROFILES,
    default_profile="near",
)
