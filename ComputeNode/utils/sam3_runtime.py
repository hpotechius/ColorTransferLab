"""Load SAM3 image inference on CUDA or CPU (including macOS).

SAM3 0.1.4 imports a Triton tracker even for image-only inference and eagerly
allocates two positional caches on CUDA. Keep these workarounds local to SAM3;
changing torch's tensor factories would also affect color-transfer algorithms.
"""

from contextlib import contextmanager
from pathlib import Path
import sys
from threading import RLock
from types import MethodType, ModuleType

_build_lock = RLock()


def _unsupported_tracker_edt(*args, **kwargs):
    raise RuntimeError(
        "SAM3 video tracking requires Triton/CUDA. "
        "The ComputeNode CPU backend supports text-prompted image segmentation."
    )


def _encode_empty_boxes(self, boxes, boxes_mask, boxes_labels, img_feats):
    # Text prompts contain no boxes. Upstream still calls pin_memory() while
    # encoding that empty tensor, which can crash CPU-only macOS PyTorch.
    if boxes.shape[0] != 0:
        raise RuntimeError("The SAM3 CPU backend supports text prompts only.")
    return boxes.new_empty((0, boxes.shape[1], self.d_model)), boxes_mask


@contextmanager
def _cpu_constructors(builder):
    position_encoding = builder.PositionEmbeddingSine
    transformer_decoder = builder.TransformerDecoder

    def lazy_position_encoding(*args, **kwargs):
        # The first forward pass populates the cache on the input's device.
        kwargs["precompute_resolution"] = None
        return position_encoding(*args, **kwargs)

    def lazy_transformer_decoder(*args, **kwargs):
        kwargs["resolution"] = None
        return transformer_decoder(*args, **kwargs)

    builder.PositionEmbeddingSine = lazy_position_encoding
    builder.TransformerDecoder = lazy_transformer_decoder
    try:
        yield
    finally:
        builder.PositionEmbeddingSine = position_encoding
        builder.TransformerDecoder = transformer_decoder


def _tokenizer_path(builder):
    # Source installs include this file; some PyPI wheels omit the assets.
    package_dir = Path(builder.__file__).parent
    for candidate in (
        package_dir / "assets" / "bpe_simple_vocab_16e6.txt.gz",
        package_dir.parent / "assets" / "bpe_simple_vocab_16e6.txt.gz",
    ):
        if candidate.is_file():
            return str(candidate)

    # SAM3 uses the same BPE vocabulary as OpenAI CLIP.
    from clip.simple_tokenizer import default_bpe

    return default_bpe()


def load_sam3_processor(device, *, checkpoint_path=None, load_from_hf=True):
    with _build_lock:
        if device == "cpu" and "sam3.model.edt" not in sys.modules:
            # Only the unused tracker imports this CUDA-only module. Do not
            # stub Triton itself or change the CUDA implementation.
            edt = ModuleType("sam3.model.edt")
            edt.edt_triton = _unsupported_tracker_edt
            sys.modules[edt.__name__] = edt

        try:
            from sam3 import model_builder
            from sam3.model.sam3_image_processor import Sam3Processor

            bpe_path = _tokenizer_path(model_builder)
        except ImportError as error:
            raise RuntimeError(
                f"SAM3 image segmentation dependency is unavailable: {error}. "
                "Install ComputeNode/requirements.txt in the active Python environment."
            ) from error

        kwargs = dict(
            device=device,
            bpe_path=bpe_path,
            checkpoint_path=checkpoint_path,
            load_from_HF=load_from_hf,
            compile=False,
        )
        if device == "cpu":
            with _cpu_constructors(model_builder):
                model = model_builder.build_sam3_image_model(**kwargs)
            model = model.float()
            geometry = model.geometry_encoder
            geometry._encode_boxes = MethodType(_encode_empty_boxes, geometry)
        else:
            model = model_builder.build_sam3_image_model(**kwargs)

        model = model.to(device).eval()
        return Sam3Processor(model, device=device)
