"""
YOLO object detection on the camera (general-purpose COCO model, 80 classes).

The network runs on the OAK itself (DetectionNetwork). Following Luxonis' DepthAI v3
"Detection network" example, the model comes from the Luxonis model zoo by name
(dai.NNModelDescription("yolov6-nano")): it is downloaded the first time the pipeline starts
(the Pi needs internet once) and cached afterwards.

Streams
    rgb         the exact frame the network analysed (network input size, e.g. 512x288)
    annotated   rgb with the detections drawn, for viewing
Data
    detections  list of {"label", "label_id", "confidence", "box": [xmin, ymin, xmax, ymax]}
                with box normalised to 0..1 of the frame. [] when nothing is found.
Sync group
    det         [rgb, detections]: each frame together with its own detections
                -> /capture?streams=rgb,detections, /groups/det/live

Frames and detections are paired on the host by sequence number: the network's passthrough
output carries exactly the frames it ran on, one detections message per frame.
"""

from collections import OrderedDict

import cv2
import depthai as dai

from camera.pipeline_definition import PipelineDefinition

MAX_PENDING = 30          # unmatched messages kept per queue while waiting for their partner


def build_yolo(pipeline, device, model="yolov6-nano", fps=10, confidence_threshold=0.5):
    cam = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    det = pipeline.create(dai.node.DetectionNetwork).build(cam, dai.NNModelDescription(model), float(fps))
    det.setConfidenceThreshold(float(confidence_threshold))
    det.input.setBlocking(False)              # drop frames rather than queue them if the NN is busy

    try:
        labels = list(det.getClasses() or [])
    except TypeError:
        labels = []

    return {
        "frames": det.passthrough.createOutputQueue(),
        "detections": det.out.createOutputQueue(),
        "_labels": labels,
        "_pending": {"frames": OrderedDict(), "detections": OrderedDict()},
    }


def _detection_dict(d, labels):
    label_id = int(d.label)
    name = labels[label_id] if 0 <= label_id < len(labels) else str(label_id)
    clip = lambda v: min(1.0, max(0.0, float(v)))
    return {"label": name, "label_id": label_id, "confidence": round(float(d.confidence), 3),
            "box": [round(clip(d.xmin), 4), round(clip(d.ymin), 4), round(clip(d.xmax), 4), round(clip(d.ymax), 4)]}


def draw_detections(frame, detections):
    out = frame.copy()
    h, w = out.shape[:2]
    for det in detections:
        x1, y1, x2, y2 = det["box"]
        p1, p2 = (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h))
        cv2.rectangle(out, p1, p2, (0, 255, 0), 2)
        cv2.putText(out, f"{det['label']} {det['confidence']:.2f}", (p1[0] + 2, max(12, p1[1] - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1, cv2.LINE_AA)
    return out


def yolo_transform(output_queues):
    pending = output_queues["_pending"]
    for key in ("frames", "detections"):
        while True:
            msg = output_queues[key].tryGet()
            if msg is None:
                break
            pending[key][msg.getSequenceNum()] = msg
            while len(pending[key]) > MAX_PENDING:
                pending[key].popitem(last=False)

    matched = [seq for seq in pending["detections"] if seq in pending["frames"]]
    if not matched:
        return None
    seq = max(matched)                                  # newest complete pair
    frame_msg, det_msg = pending["frames"][seq], pending["detections"][seq]
    for key in pending:                                 # older ones will never be needed
        for s in [s for s in pending[key] if s <= seq]:
            del pending[key][s]

    frame = frame_msg.getCvFrame()
    detections = [_detection_dict(d, output_queues["_labels"]) for d in det_msg.detections]
    ts = frame_msg.getTimestamp().total_seconds()
    return {
        "img_out": {"rgb": frame, "annotated": draw_detections(frame, detections)},
        "data": {"detections": detections},             # always present, [] if nothing found
        "timestamps": {"rgb": ts, "annotated": ts},
    }


YOLO_PIPELINE = PipelineDefinition(
    name="yolo coco",
    description="YOLO object detection (COCO, 80 classes) running on the camera",
    build_fn=build_yolo,
    runtime_transform_fn=yolo_transform,
    outputs={
        "rgb": {"kind": "color", "dtype": "uint8", "channels": 3, "calibration": "CAM_A",
                "description": "the exact frame the network analysed (network input size)"},
        "annotated": {"kind": "color", "dtype": "uint8", "channels": 3,
                      "description": "rgb with the detections drawn (for viewing)"},
    },
    data_outputs={
        "detections": {"description": "objects found in the rgb frame of the same set",
                       "format": "list of {label, label_id, confidence, box: [xmin, ymin, xmax, ymax] "
                                 "normalised 0..1}; [] when nothing is found"},
    },
    sync_groups={"det": ["rgb", "detections"]},
    params={
        "model": {"type": "choice", "default": "yolov6-nano", "choices": ["yolov6-nano"],
                  "description": "model from the Luxonis model zoo (downloaded on first start)"},
        "fps": {"type": "int", "default": 10, "min": 1, "max": 30,
                "description": "frames per second fed to the network"},
        "confidence_threshold": {"type": "float", "default": 0.5, "min": 0.05, "max": 0.95,
                                 "description": "minimum confidence for a detection"},
    },
)
