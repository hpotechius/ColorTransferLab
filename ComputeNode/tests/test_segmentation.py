import unittest
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import torch

from ColorTransferLib.DataTypes.Image import Image
from utils import segmentation
from utils import sam3_runtime
from utils.sam3_runtime import _cpu_constructors, _encode_empty_boxes


class SegmentationTests(unittest.TestCase):
    def test_cpu_text_prompts_reuse_image_and_merge_by_score(self):
        state = {}
        processor = Mock()
        processor.set_image.return_value = state
        detections = {
            "sky": {
                "masks": torch.tensor([[[[1, 1, 0], [0, 0, 0]]]]),
                "scores": torch.tensor([0.6]),
            },
            "person": {
                "masks": torch.tensor([
                    [[[0, 1, 0], [0, 1, 0]]],
                    [[[1, 1, 1], [1, 1, 1]]],
                ]),
                "scores": torch.tensor([0.9, 0.4]),
            },
            "cat": {"masks": torch.empty((0, 1, 2, 3)), "scores": torch.empty(0)},
        }

        def detect(*, prompt, state):
            self.assertTrue(torch.is_inference_mode_enabled())
            return detections[prompt]

        processor.set_text_prompt.side_effect = detect
        classes = [
            {"name": "sky", "color": "#0000FF", "enabled": True},
            {"name": "person", "color": "#FF0000", "enabled": True},
            {"name": "cat", "color": "#00FF00", "enabled": True},
            {"name": "disabled", "color": "#FFFFFF", "enabled": False},
        ]
        with (
            patch.object(torch.cuda, "is_available", return_value=False),
            patch.object(torch, "autocast", side_effect=AssertionError("CPU used CUDA autocast")),
            patch.object(segmentation, "load_sam3_processor", return_value=processor) as loader,
            patch.object(segmentation.Utils, "printINFO"),
        ):
            result = segmentation.segment(
                SimpleNamespace(window=None), Image(array=np.zeros((2, 3, 3))), classes
            )

        loader.assert_called_once_with("cpu")
        processor.set_image.assert_called_once()
        self.assertEqual(processor.set_image.call_args.args[0].size, (3, 2))
        self.assertEqual(processor.set_text_prompt.call_count, 3)
        for call in processor.set_text_prompt.call_args_list:
            self.assertIs(call.kwargs["state"], state)
        np.testing.assert_array_equal(result.get_raw(), [
            [[0, 0, 1], [1, 0, 0], [0, 0, 0]],
            [[0, 0, 0], [1, 0, 0], [0, 0, 0]],
        ])

    def test_cuda_retains_mixed_precision(self):
        processor = Mock()
        processor.set_text_prompt.return_value = {"masks": None, "scores": None}
        with (
            patch.object(torch.cuda, "is_available", return_value=True),
            patch.object(torch, "autocast", side_effect=lambda *a, **k: nullcontext()) as autocast,
            patch.object(segmentation, "load_sam3_processor", return_value=processor) as loader,
            patch.object(segmentation.Utils, "printINFO"),
        ):
            result = segmentation.segment(
                SimpleNamespace(window=None), Image(array=np.zeros((2, 3, 3))),
                [{"name": "sky", "color": "#0000FF", "enabled": True}],
            )
        loader.assert_called_once_with("cuda")
        self.assertEqual(autocast.call_count, 2)
        for call in autocast.call_args_list:
            self.assertEqual(call.args, ("cuda",))
            self.assertEqual(call.kwargs, {"dtype": torch.bfloat16})
        self.assertFalse(result.get_raw().any())


class CpuCompatibilityTests(unittest.TestCase):
    def test_loader_passes_device_to_model_and_processor(self):
        for device in ("cpu", "cuda"):
            with self.subTest(device=device):
                model = Mock()
                model.float.return_value = model
                model.to.return_value = model
                model.eval.return_value = model
                builder = Mock()
                builder.build_sam3_image_model.return_value = model
                processor_class = Mock()
                with (
                    patch.dict(sys.modules, {
                        "sam3": SimpleNamespace(model_builder=builder),
                        "sam3.model.sam3_image_processor": SimpleNamespace(Sam3Processor=processor_class),
                    }),
                    patch.object(sam3_runtime, "_tokenizer_path", return_value="vocabulary.gz"),
                ):
                    processor = sam3_runtime.load_sam3_processor(device, checkpoint_path="model.pt")
                self.assertIs(processor, processor_class.return_value)
                builder.build_sam3_image_model.assert_called_once_with(
                    device=device, bpe_path="vocabulary.gz", checkpoint_path="model.pt",
                    load_from_HF=True, compile=False,
                )
                model.to.assert_called_once_with(device)
                processor_class.assert_called_once_with(model, device=device)
                if device == "cpu":
                    model.float.assert_called_once()
                    self.assertIs(model.geometry_encoder._encode_boxes.__func__, _encode_empty_boxes)
                else:
                    model.float.assert_not_called()

    def test_constructor_overrides_restore_after_failed_build(self):
        position = Mock()
        decoder = Mock()
        builder = SimpleNamespace(PositionEmbeddingSine=position, TransformerDecoder=decoder)
        with self.assertRaisesRegex(RuntimeError, "checkpoint unavailable"):
            with _cpu_constructors(builder):
                builder.PositionEmbeddingSine(precompute_resolution=1008)
                builder.TransformerDecoder(resolution=1008, stride=14)
                raise RuntimeError("checkpoint unavailable")
        position.assert_called_once_with(precompute_resolution=None)
        decoder.assert_called_once_with(resolution=None, stride=14)
        self.assertIs(builder.PositionEmbeddingSine, position)
        self.assertIs(builder.TransformerDecoder, decoder)

    def test_empty_box_encoding_never_pins_cpu_memory(self):
        boxes = torch.empty((0, 1, 4))
        mask = torch.empty((1, 0), dtype=torch.bool)
        encoder = SimpleNamespace(d_model=256)
        with patch.object(torch.Tensor, "pin_memory", side_effect=AssertionError("CPU memory pinned")):
            embeddings, output_mask = _encode_empty_boxes(encoder, boxes, mask, None, None)
        self.assertEqual(embeddings.shape, (0, 1, 256))
        self.assertEqual(embeddings.device.type, "cpu")
        self.assertIs(output_mask, mask)
        with self.assertRaisesRegex(RuntimeError, "text prompts only"):
            _encode_empty_boxes(encoder, torch.zeros((1, 1, 4)), mask, None, None)


if __name__ == "__main__":
    unittest.main()
