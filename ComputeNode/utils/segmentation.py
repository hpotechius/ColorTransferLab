"""
Copyright 2026 by Herbert Potechius,
Technical University of Berlin
Faculty IV - Electrical Engineering and Computer Science - Institute of Telecommunication Systems - Communication Systems Group
All rights reserved.
This file is released under the "MIT License Agreement".
Please see the LICENSE file that should have been included as part of this package.
"""

from contextlib import nullcontext

import torch
import numpy as np
from PIL import Image as PILImage
from ColorTransferLib.DataTypes.Image import Image
from utils.utils import Utils

from utils.sam3_runtime import load_sam3_processor

# ------------------------------------------------------------------------------------------------------------------
# Converts a hex color string (e.g., "#RRGGBB") to a BGR tuple.
# ------------------------------------------------------------------------------------------------------------------
def hex_to_bgr(hex_str):
    h = hex_str.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"Invalid hex color '{hex_str}', expected 6 hex digits.")
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (b, g, r)

# ------------------------------------------------------------------------------------------------------------------
# Performs semantic segmentation on the input image.
# ------------------------------------------------------------------------------------------------------------------
@torch.inference_mode()
def segment(client, input_image, segment_classes):
    # The upstream SAM3 image model supports CUDA and CPU. Use CPU on macOS;
    # the CUDA-only tracker and positional caches are handled by the loader.
    device = "cuda" if torch.cuda.is_available() else "cpu"
    Utils.printINFO(f"Loading SAM3 model on {device}...", client.window)
    processor = load_sam3_processor(device)

    # ======================================
    # Load image
    # ======================================
    in_image_np = input_image.get_raw() * 255
    print("raw shape from ColorTransferLib:", in_image_np.shape)

    # Ensure we have a Numpy array
    if not isinstance(in_image_np, np.ndarray):
        in_image_np = np.array(in_image_np)

    # Cast to uint8 (0–255) - here we assume the values are already in the appropriate range
    if in_image_np.dtype != np.uint8:
        in_image_np = in_image_np.astype(np.uint8)

    # Convert Numpy array to PIL Image (expects HWC format)
    in_image = PILImage.fromarray(in_image_np)
    W, H = in_image.size
    Utils.printINFO(f"Input image loaded: {W}x{H} pixels", client.window)

    # Prepare maps for whole image
    semantic_output = np.zeros((H, W, 3), dtype=np.uint8)
    score_map = np.zeros((H, W), dtype=np.float32)

    # Encode the image once, then reuse the features for each text prompt.
    autocast = torch.autocast("cuda", dtype=torch.bfloat16) if device == "cuda" else nullcontext()
    with autocast:
        inference_state = processor.set_image(in_image)

    for segment in segment_classes:
        if segment["enabled"]:
            Utils.printINFO(f"Finding objects of class: '{segment['name']}'", client.window)

            autocast = torch.autocast("cuda", dtype=torch.bfloat16) if device == "cuda" else nullcontext()
            with autocast:
                output = processor.set_text_prompt(
                    state=inference_state,
                    prompt=segment["name"]
                )

            masks = output["masks"]      # (N,1,H,W)
            print(f" → Masks shape: {masks.shape if masks is not None else None}")
            scores = output["scores"]    # (N)

            if masks is None or len(masks) == 0:
                print(" → No detections.")
                continue

            print(f" → Found {len(masks)} instance(s)")

            # segment["color"] should be expected as a hex string, e.g. "#FF0000"
            class_color = hex_to_bgr(segment["color"])

            # ======================================
            # Pixel-level highest-score selection
            # ======================================
            for i, (mask, score) in enumerate(zip(masks, scores)):
                if score < 0.5:
                    continue

                print(f"   Instance {i} — score={score:.3f}")

                mask_bin = (mask.squeeze(0).cpu().numpy() > 0.5)

                # Mask contains only the area where THIS instance claims ownership
                s = float(score)   # Extract float once
                update_pixels = mask_bin & (s > score_map)

                # Update the winning score
                score_map[update_pixels] = s

                # Update semantic label ONLY where this instance wins
                semantic_output[update_pixels] = class_color

    # ======================================
    # Save output image
    # ======================================
    out_img = Image(array=semantic_output)

    Utils.printINFO(f"Calculated semantic segmentation", client.window)

    return out_img

