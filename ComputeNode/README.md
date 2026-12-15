---
title: ColorTransferLab Backend
emoji: 🎨
colorFrom: yellow
colorTo: pink
sdk: docker
app_port: 7860
---

# ColorTransferLab Backend

Browser-based ComputeNode for ColorTransferLab.

Set the following Space secrets in Settings before starting the Space:

```text
COMPUTENODE_WEB_PASSWORD=<your-password>
HF_TOKEN=<your-hugging-face-read-token>
```

The login username is `hpotechius`. The reduced database is downloaded from
the ColorTransferLab dataset on first startup.

For SAM3 segmentation, the account that owns `HF_TOKEN` must have approved
access to [facebook/sam3](https://huggingface.co/facebook/sam3). A local
`hf auth login` does not authenticate the Space; the token must be configured
as a Space secret, not committed to the repository.

The Docker build installs SAM3 and its tokenizer from `requirements_hf.txt`.
Rebuild the Space after updating these requirements. On CPU hardware, image
segmentation uses the CPU compatibility path and runs in a background worker.
The first request downloads about 3.5 GB of model weights. Later requests reuse
the cache while it is available; CPU inference can take substantially longer
than GPU inference.
