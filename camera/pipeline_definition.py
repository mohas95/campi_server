from dataclasses import dataclass, field
from typing import Callable, Union


@dataclass
class PipelineDefinition:
    """
    A DepthAI pipeline the server can run. A use case (plant RGB-D capture, detections, ...)
    lives entirely in one of these; the server only knows streams, data and sync groups.

    build_fn(pipeline, device, **build_params) -> output_queues (dict)
        Creates the nodes on the device and returns whatever the transform needs.

    runtime_transform_fn(output_queues, **transform_params) -> dict | None
        Called in a loop by the camera thread. Returns None (nothing new) or:
            {"img_out": {stream: np.ndarray},        # image outputs
             "data": {name: JSON-serialisable},       # non-image outputs (optional)
             "timestamps": {stream: seconds}}         # device timestamps (optional)
        Streams of a sync group must arrive together in the same call (e.g. from a
        dai.node.Sync MessageGroup) for /capture to return them as synchronised.

    outputs: {stream: metadata} or a function(output_queues) -> {stream: metadata}
        Describes each image stream, served by /streams and in /capture metadata. Keys:
            kind         "color", "mono", "depth", "disparity", ... (free text)
            dtype        "uint8", "uint16", ...
            channels     1 or 3
            units        e.g. "mm" for depth
            range        [min, max] in units: fixed range used to colour depth for display
            calibration  camera socket whose calibration applies, e.g. "CAM_A"
            aligned_to   stream this one is pixel-aligned with
            description  free text

    sync_groups: {group: [stream, ...]}
        Streams captured at the same moment, returned together by /capture.

    output_meta_fn: legacy. Returns {"img_streams": [...], "data_streams": [...]}. Used only
        when `outputs` isn't given.
    """
    name: str
    build_fn: Callable
    runtime_transform_fn: Callable
    output_meta_fn: Union[Callable, None] = None
    description: str = ""
    default_build_params: dict = field(default_factory=dict)
    default_transform_params: dict = field(default_factory=dict)
    outputs: Union[dict, Callable, None] = None
    sync_groups: dict = field(default_factory=dict)

    def build(self, pipeline, device, **overrides):
        params = {**self.default_build_params, **overrides}
        return self.build_fn(pipeline, device, **params)

    def transform(self, output_queues, **overrides):
        params = {**self.default_transform_params, **overrides}
        return self.runtime_transform_fn(output_queues,**params)

    def get_outputs(self, output_queues):
        """{stream: metadata} for the built pipeline."""
        if callable(self.outputs):
            return dict(self.outputs(output_queues) or {})
        if self.outputs:
            return {name: dict(meta) for name, meta in self.outputs.items()}
        legacy = self.output_meta_fn(output_queues=output_queues) if self.output_meta_fn else {}
        return {name: {} for name in (legacy or {}).get("img_streams", [])}

    def get_output_meta(self, output_queues):
        """Legacy summary {"img_streams": [...], "data_streams": [...]}."""
        if self.output_meta_fn and not self.outputs:
            return self.output_meta_fn(output_queues=output_queues) or {}
        return {"img_streams": list(self.get_outputs(output_queues)), "data_streams": []}
