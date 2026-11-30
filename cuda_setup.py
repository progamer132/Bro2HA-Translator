"""
cuda_setup.py - Locate and register NVIDIA CUDA/cuBLAS/cuDNN DLLs
Ensures cublas64_12.dll and cudnn DLLs are loaded without requiring a full CUDA Toolkit.
Silences non-critical Hugging Face warnings.
"""

import os
import site
import warnings

def init_cuda_environment():
    """
    Locates nvidia/cublas/bin and nvidia/cudnn/bin in site-packages,
    registers them with os.add_dll_directory(), and prepends them to PATH.
    Also silences non-critical Hugging Face token warnings.
    """
    # 1. Silence Hugging Face HF_TOKEN and symlink warnings
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    warnings.filterwarnings("ignore", message=".*HF_TOKEN.*")
    warnings.filterwarnings("ignore", message=".*huggingface_hub.*")
    try:
        import huggingface_hub.utils.logging as hf_logging
        hf_logging.set_verbosity_error()
    except Exception:
        pass

    # 2. Register NVIDIA DLL directories
    search_dirs = list(site.getsitepackages())
    if hasattr(site, "getusersitepackages"):
        user_site = site.getusersitepackages()
        if isinstance(user_site, str):
            search_dirs.append(user_site)
        elif isinstance(user_site, (list, tuple)):
            search_dirs.extend(user_site)

    registered_paths = []
    for base in search_dirs:
        for sub in ["cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"]:
            bin_dir = os.path.join(base, "nvidia", sub, "bin")
            if os.path.isdir(bin_dir):
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(bin_dir)
                    except Exception:
                        pass
                current_path = os.environ.get("PATH", "")
                if bin_dir not in current_path:
                    os.environ["PATH"] = bin_dir + os.pathsep + current_path
                registered_paths.append(bin_dir)

    return registered_paths

# Initialize immediately when imported
_initialized_paths = init_cuda_environment()
