"""Makes every ComfyUI job wait its turn for the graphics card. Adds no nodes."""

import gc

import comfy.model_management
import execution

from .gate import make_execute_async

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]


def free_card(executor):
    """The same steps ComfyUI takes for its own "free memory" request."""
    comfy.model_management.unload_all_models()
    executor.reset()
    gc.collect()
    comfy.model_management.soft_empty_cache()


execution.PromptExecutor.execute_async = make_execute_async(
    execution.PromptExecutor.execute_async, execution.PromptRun, free_card
)
