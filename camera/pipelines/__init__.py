import importlib
import json
import sys

from paths import BASE_DIR, CUSTOM_PIPELINES_CONFIG, DEFAULT_PIPELINES_CONFIG

# pipelines are imported by module path ("custom_pipelines.my_pipeline.MY_PIPELINE",
# "camera.pipelines.rgbd.RGBD_PIPELINE"): make sure the repository folder is on the import
# path, whatever directory the server was started from
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

custom_pipeline_config = {}
AVAILABLE_PIPELINES={}

# your list (in CONFIG_DIR) replaces the built-in default list (in the repository)
config_path = CUSTOM_PIPELINES_CONFIG if CUSTOM_PIPELINES_CONFIG.exists() else DEFAULT_PIPELINES_CONFIG

print(f"Loading pipelines configuration found at: {config_path}")

with open(config_path) as f:
    custom_pipeline_config = json.load(f)

def load_depthai_pipeline(import_path):
    module_path, object_name = import_path.rsplit(".", 1)

    module = importlib.import_module(module_path)
    return getattr(module, object_name)




for key, import_path in custom_pipeline_config.items():
    try:
        pipeline = load_depthai_pipeline(import_path)
        AVAILABLE_PIPELINES[pipeline.name] = pipeline
        print(f"Pipeline loaded: {pipeline.name}")
    except Exception as e:
        print(f"Failed to load pipeline {key}: {import_path}")
        print(e)
