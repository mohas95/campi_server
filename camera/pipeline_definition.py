# campi: Copyright (C) Mohamed Debbagh and the campi contributors.
# Licensed under the GNU GPL v3 or later (LICENSE), with the campi Plugin Exception
# (PLUGIN-EXCEPTION.md): plugins and pipelines that use campi only through this interface
# may be distributed under any licence.
import inspect
import re
from dataclasses import dataclass, field
from typing import Callable, Union

PARAM_TYPES = ("int", "float", "bool", "choice", "size", "string")
COLOR_PATTERN = r"#[0-9a-fA-F]{6}"       # a "string" with "format": "color": #rrggbb


@dataclass
class PipelineDefinition:
    """
    A DepthAI pipeline the server can run. A use case (plant RGB-D capture, detections, ...)
    lives entirely in one of these; the server only knows streams, data, sync groups and
    parameters.

    build_fn(pipeline, device, **build_args) -> output_queues (dict)
        Creates the nodes on the device and returns whatever the transform needs.

    runtime_transform_fn(output_queues, **transform_params) -> dict | None
        Called in a loop by the camera thread. Returns None (nothing new) or:
            {"img_out": {stream: np.ndarray},        # image outputs
             "data": {name: JSON-serialisable},       # non-image outputs (optional)
             "timestamps": {stream: seconds}}         # device timestamps (optional)
        Streams of a sync group must arrive together in the same call (e.g. from a
        dai.node.Sync MessageGroup) for /capture to return them as synchronised.

    outputs: {stream: metadata}, or a function(output_queues[, params]) -> {stream: metadata}
        Describes each image stream (served by /streams and in /capture metadata). Keys:
        kind, dtype, channels, width, height, units, range, calibration, aligned_to,
        undistorted, description.

    sync_groups: {group: [member, ...]}
        Outputs captured at the same moment: image streams and/or data names. Every member
        must be returned in the same transform call (img_out for images, data for data;
        return the data key even when empty, e.g. "detections": []). /capture returns them
        together, and /groups/<group>/live streams each matched set as it happens.

    data_outputs: {name: metadata}, or a function(output_queues[, params]) -> {name: metadata}
        Optional description of non-image outputs (shown in /streams), e.g.
        {"detections": {"description": "...", "format": "list of {label, confidence, box}"}}.

    params: {name: spec}
        Settings users can change (web page, /configure "params", POST /pipeline/params).
        spec keys:
            type         "int" | "float" | "bool" | "choice" | "size" ("WxH" string) | "string"
            default      value in API form (sizes as "1280x960")
            min, max     for int / float
            choices      for choice / size
            description  shown in the web page
            pattern      for string: a regular expression the whole value must match (an empty
                         value is allowed if allow_empty), with pattern_hint as the error message
            format       for string: "color" shows a colour picker; the value is "#rrggbb"
            group        optional heading in the web page
            live         True if a change applies without restarting the pipeline (it only
                         affects metadata / display); otherwise the pipeline is rebuilt
        Values are passed to build_fn as keyword arguments (sizes as (w, h) tuples).

    profiles: {name: {param: value}}   named presets; default_profile applied when none given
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
    data_outputs: Union[dict, Callable, None] = None
    params: dict = field(default_factory=dict)
    profiles: dict = field(default_factory=dict)
    default_profile: Union[str, None] = None

    # ------------------------------------------------------------------ running
    def build(self, pipeline, device, params=None, **overrides):
        """params: API-form values (from resolve_params); overrides: raw build kwargs."""
        args = {**self.default_build_params, **self.build_args(params or self.resolve_params()[0]),
                **overrides}
        return self.build_fn(pipeline, device, **args)

    def transform(self, output_queues, **overrides):
        args = {**self.default_transform_params, **overrides}
        return self.runtime_transform_fn(output_queues, **args)

    def get_outputs(self, output_queues, params=None):
        """{stream: metadata} for the built pipeline."""
        if callable(self.outputs):
            fn = self.outputs
            try:
                n_args = len(inspect.signature(fn).parameters)
            except (TypeError, ValueError):
                n_args = 1
            result = fn(output_queues, params) if n_args >= 2 else fn(output_queues)
            return dict(result or {})
        if self.outputs:
            return {name: dict(meta) for name, meta in self.outputs.items()}
        legacy = self.output_meta_fn(output_queues=output_queues) if self.output_meta_fn else {}
        return {name: {} for name in (legacy or {}).get("img_streams", [])}

    def get_data_outputs(self, output_queues, params=None):
        """{data name: metadata}: declared data outputs plus data members of sync groups."""
        result = {}
        if callable(self.data_outputs):
            fn = self.data_outputs
            try:
                n_args = len(inspect.signature(fn).parameters)
            except (TypeError, ValueError):
                n_args = 1
            result = dict((fn(output_queues, params) if n_args >= 2 else fn(output_queues)) or {})
        elif self.data_outputs:
            result = {name: dict(meta) for name, meta in self.data_outputs.items()}
        image_streams = set(self.get_outputs(output_queues, params))
        for members in (self.sync_groups or {}).values():
            for m in members:
                if m not in image_streams:
                    result.setdefault(m, {})
        return result

    def get_output_meta(self, output_queues):
        """Legacy summary {"img_streams": [...], "data_streams": [...]}."""
        if self.output_meta_fn and not self.outputs:
            return self.output_meta_fn(output_queues=output_queues) or {}
        return {"img_streams": list(self.get_outputs(output_queues)), "data_streams": []}

    # ------------------------------------------------------------------ parameters
    def describe(self):
        """JSON description for /pipelines and the web page."""
        return {"name": self.name, "description": self.description,
                "params": {n: dict(s) for n, s in self.params.items()},
                # JSON objects may be re-ordered (Flask sorts keys); the list keeps declaration order
                "param_order": list(self.params),
                "profiles": {n: dict(p) for n, p in self.profiles.items()},
                "default_profile": self.default_profile,
                "data_outputs": ({n: dict(m) for n, m in self.data_outputs.items()}
                                 if isinstance(self.data_outputs, dict) else None),
                "sync_groups": {g: list(m) for g, m in self.sync_groups.items()}}

    def param_defaults(self):
        return {name: spec.get("default") for name, spec in self.params.items()}

    def resolve_params(self, params=None, profile=None, base=None):
        """
        Effective parameter values (API form) and the profile used.
        Order: declared defaults < base (e.g. the running values) < profile < explicit params.
        Raises ValueError for unknown profiles, unknown parameters or invalid values.
        """
        values = self.param_defaults()
        if base:
            values.update({k: v for k, v in base.items() if k in self.params})
        if profile is None and base is None:
            profile = self.default_profile
        if profile:
            if profile not in self.profiles:
                raise ValueError(f"unknown profile '{profile}' for pipeline '{self.name}' "
                                 f"(available: {', '.join(self.profiles) or 'none'})")
            values.update(self.profiles[profile])
        errors = []
        for key, value in (params or {}).items():
            if key not in self.params:
                errors.append(f"unknown parameter '{key}' (available: {', '.join(self.params) or 'none'})")
                continue
            try:
                values[key] = coerce_param(key, self.params[key], value)
            except ValueError as e:
                errors.append(str(e))
        if errors:
            raise ValueError("; ".join(errors))
        return values, profile

    def matching_profile(self, values):
        """Name of the first profile whose settings all equal `values`, else None (custom)."""
        for name, preset in self.profiles.items():
            if all(values.get(k) == v for k, v in preset.items()):
                return name
        return None

    def live_params(self):
        return {n for n, s in self.params.items() if s.get("live")}

    def build_args(self, params):
        """API-form values -> keyword arguments for build_fn (sizes become (w, h) tuples)."""
        args = {}
        for key, value in (params or {}).items():
            spec = self.params.get(key, {})
            args[key] = parse_size(value) if spec.get("type") == "size" else value
        return args


def parse_size(value):
    if isinstance(value, (list, tuple)):
        return int(value[0]), int(value[1])
    w, h = str(value).lower().split("x")
    return int(w), int(h)


def coerce_param(name, spec, value):
    """Convert/validate one value from JSON or a form into its API form."""
    ptype = spec.get("type")
    try:
        if ptype == "int":
            if isinstance(value, bool) or float(value) != int(float(value)):
                raise ValueError
            v = int(float(value))
        elif ptype == "float":
            if isinstance(value, bool):
                raise ValueError
            v = float(value)
        elif ptype == "bool":
            if isinstance(value, bool):
                return value
            if str(value).lower() in ("true", "1", "yes", "on"):
                return True
            if str(value).lower() in ("false", "0", "no", "off"):
                return False
            raise ValueError
        elif ptype == "size":
            w, h = parse_size(value)
            v = f"{w}x{h}"
        elif ptype == "string":
            if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                raise ValueError
            v = str(value).strip()
        else:                                           # choice
            v = value
    except (ValueError, TypeError, AttributeError):
        raise ValueError(f"'{name}': invalid {ptype} value {value!r}")

    if ptype in ("int", "float"):
        if "min" in spec and v < spec["min"]:
            raise ValueError(f"'{name}': {v} is below the minimum {spec['min']}")
        if "max" in spec and v > spec["max"]:
            raise ValueError(f"'{name}': {v} is above the maximum {spec['max']}")
    if spec.get("choices") is not None and v not in spec["choices"]:
        raise ValueError(f"'{name}': {v!r} is not one of {spec['choices']}")
    if ptype == "string":
        if not v and not spec.get("allow_empty", False):
            raise ValueError(f"'{name}': must not be empty")
        if len(v) > spec.get("max_length", 500):
            raise ValueError(f"'{name}': longer than {spec.get('max_length', 500)} characters")
        schemes = spec.get("schemes")
        if schemes and v and v.split("://", 1)[0].lower() not in schemes:
            raise ValueError(f"'{name}': must start with one of {', '.join(s + '://' for s in schemes)}")
        if any(c in v for c in spec.get("forbidden_chars", "")):
            raise ValueError(f"'{name}': must not contain any of {spec['forbidden_chars']!r}")
        pattern = spec.get("pattern") or (COLOR_PATTERN if spec.get("format") == "color" else None)
        if pattern and v and not re.fullmatch(pattern, v):
            hint = spec.get("pattern_hint") or ("must be a colour like #1e90ff" if spec.get("format") == "color"
                                                 else f"must match {pattern}")
            raise ValueError(f"'{name}': {hint} (got {v!r})")
    return v
