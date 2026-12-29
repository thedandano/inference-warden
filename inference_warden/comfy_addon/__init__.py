"""ComfyUI add-on: asks the Inference Warden for the card before each job runs."""

import execution

from .gate import make_execute_async

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

execution.PromptExecutor.execute_async = make_execute_async(
    execution.PromptExecutor.execute_async, execution.PromptRun
)
