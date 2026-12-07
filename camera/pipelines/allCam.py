import depthai as dai
from camera.pipeline_definition import PipelineDefinition
from camera.pipelines.sensor_utils import fit_to_sensor


def build_all_cam_pipeline(pipeline, device, size, fps):

    sockets = device.getConnectedCameras()
    output_queues={}
    for socket in sockets:
        cam = pipeline.create(dai.node.Camera).build(socket)
        # one size for every module, scaled down for sensors that can't produce it
        # (e.g. 1920x1080 on a 1280x800 stereo camera -> 1280x720)
        out_size = fit_to_sensor(device, socket, size, label=str(socket))

        # output_queues[str(socket)] = cam.requestFullResolutionOutput().createOutputQueue()
        output_queues[str(socket)] = cam.requestOutput(out_size, type=dai.ImgFrame.Type.NV12, 
                              resizeMode=dai.ImgResizeMode.CROP, 
                              enableUndistortion=True,
                              fps=fps).createOutputQueue()
    

    # cam = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    # output = cam.requestOutput(size, type=dai.ImgFrame.Type.NV12, 
    #                           resizeMode=dai.ImgResizeMode.CROP, 
    #                           enableUndistortion=True,
    #                           fps=fps).createOutputQueue()
    
    # return {"CAM_A_rgb":output}
    return output_queues

def default_imgframe_transform(output_queues, stream_name=None):

    output_frames = {}
    data_out={}
    errors = {}

    for name, queue in output_queues.items():
        try:
            msg = queue.tryGet()
            if msg is None:
                continue

            frame = msg.getCvFrame()

            output_frames[name] = frame

        except Exception as e:
            errors[name] = e

    if errors and len(errors) == len(output_queues):
        # every queue failed: the device is gone. Raise so the camera reconnects
        # (instead of printing an error for every queue a thousand times a second)
        raise RuntimeError(f"all {len(errors)} queues failed, e.g. {next(iter(errors.values()))}")
    for name, e in errors.items():
        print(f"[DepthAI] queue {name} error:", e)


    if not output_frames and not data_out:
        return None
    
    return {
        "img_out": output_frames,
        "data": data_out,
    }


def all_cam_output_meta(output_queues):

    img_streams =list(output_queues.keys()) or []
    data_streams = []

    if output_queues is None:
        return None

    return {"img_streams":img_streams, "data_streams":data_streams}




def all_cam_outputs(output_queues):
    """One colour stream per connected camera module, named after its socket."""
    return {name: {"kind": "color", "dtype": "uint8", "channels": 3,
                   "calibration": name.split(".")[-1],      # "CameraBoardSocket.CAM_A" -> "CAM_A"
                   "undistorted": True}
            for name in (output_queues or {})}


ALL_CAM_PIPELINE = PipelineDefinition(
    name="all cam modules pipeline",
    description="one stream per camera module",
    outputs=all_cam_outputs,
    build_fn=build_all_cam_pipeline,
    output_meta_fn=all_cam_output_meta,
    runtime_transform_fn=default_imgframe_transform,
    params={
        "size": {"type": "size", "default": "1280x800",
                 "choices": ["640x400", "1280x720", "1280x800", "1920x1080"],
                 "description": "output size of every camera module"},
        "fps": {"type": "int", "default": 20, "min": 1, "max": 60, "description": "frames per second"},
    },
    default_transform_params={}
)