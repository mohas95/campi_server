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

Minimum distance (OAK-D Pro, 400P + extended disparity): about 20 cm. Anything closer to the
camera has no depth (0). Mono cameras are fixed-focus from about 19.6 cm.
"""

from datetime import timedelta

import depthai as dai

from camera.pipeline_definition import PipelineDefinition


def build_rgbd(pipeline, device, rgb_size=(1280, 960), mono_size=(640, 400), fps=10,
               extended_disparity=True, left_right_check=True, ir_projector=0.0,
               depth_range_mm=(150, 1000)):
    cam_rgb = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    left = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_B)
    right = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_C)

    stereo = pipeline.create(dai.node.StereoDepth)
    stereo.setExtendedDisparity(extended_disparity)
    stereo.setLeftRightCheck(left_right_check)

    sync = pipeline.create(dai.node.Sync)
    sync.setSyncThreshold(timedelta(seconds=1 / (2 * fps)))     # half a frame period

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
        "_settings": {"rgb_size": tuple(rgb_size), "depth_range_mm": tuple(depth_range_mm),
                      "fps": fps, "mono_size": tuple(mono_size)},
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


def rgbd_outputs(output_queues):
    s = (output_queues or {}).get("_settings", {})
    w, h = s.get("rgb_size", (1280, 960))
    lo, hi = s.get("depth_range_mm", (150, 1000))
    return {
        "rgb": {"kind": "color", "dtype": "uint8", "channels": 3, "width": w, "height": h,
                "calibration": "CAM_A", "undistorted": True,
                "description": "colour image (BGR)"},
        "depth": {"kind": "depth", "dtype": "uint16", "channels": 1, "width": w, "height": h,
                  "units": "mm", "range": [lo, hi], "aligned_to": "rgb", "calibration": "CAM_A",
                  "description": "distance from the camera along its optical axis, aligned "
                                 "to rgb; 0 = no measurement"},
    }


RGBD_PIPELINE = PipelineDefinition(
    name="rgbd",
    description="colour + aligned depth (mm), synchronised",
    build_fn=build_rgbd,
    runtime_transform_fn=rgbd_transform,
    outputs=rgbd_outputs,
    sync_groups={"rgbd": ["rgb", "depth"]},
    default_build_params={
        "rgb_size": (1280, 960),
        "mono_size": (640, 400),
        "fps": 10,
        "extended_disparity": True,
        "left_right_check": True,
        "ir_projector": 0.0,
        "depth_range_mm": (150, 1000),
    },
)
