# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import hashlib
import json
import time
from typing import Any

from dimos.agents.annotation import skill
from dimos.agents.skill_result import SkillResult
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import In
from dimos.msgs.sensor_msgs.Image import Image


class ObserveSkillConfig(ModuleConfig):
    encode_image: bool = False
    """Return an MCP-native image observation instead of a bare Image.

    The MCP server can only forward ``agent_encode`` content. A bare Image
    becomes a text repr and the Agent never receives pixels; enabling this
    keeps the legacy return type off and gives the Agent an actual
    ``image_url`` content item.
    """


class ImageObservationResult(SkillResult):
    """A tool result carrying the frame as text metadata plus image content."""

    def to_json(self) -> dict[str, Any]:
        payload = super().to_json()
        # The data URL is already the image content item; do not duplicate the
        # base64 payload in the text form. Copy so agent_encode still has the
        # original metadata.
        metadata = dict(payload.get("metadata") or {})
        metadata.pop("image_url", None)
        if metadata:
            payload["metadata"] = metadata
        else:
            payload.pop("metadata", None)
        return payload

    def agent_encode(self) -> list[dict[str, Any]]:
        return [
            {"type": "text", "text": json.dumps(self.to_json())},
            {"type": "image_url", "image_url": {"url": self.metadata["image_url"]}},
        ]


class ObserveSkill(Module):
    """Gives any robot agent the ability to observe the current camera image."""

    config: ObserveSkillConfig
    color_image: In[Image]

    _frame_timeout: float = 5.0

    @skill
    def observe(self) -> Image | SkillResult:
        """Returns the current video frame from the robot camera. Use this skill for any visual world queries.

        This skill provides the current camera view for perception tasks.
        Raises TimeoutError when no frame arrives within the frame timeout.
        """
        try:
            image = self.color_image.get_next(timeout=self._frame_timeout)
        except Exception as exc:
            raise TimeoutError(
                f"No camera frame received within {self._frame_timeout} seconds; "
                "the camera may not be running."
            ) from exc
        if not self.config.encode_image:
            return image
        # The policy prompt's preprocessing already owns the BGR->RGB and
        # resize rules; reuse it so the Agent sees the same pixels the model
        # would.
        from dimos.navigation.experimental.active_vln.skill import (
            _image_to_data_url,
        )

        url = _image_to_data_url(image, 80000)
        digest = hashlib.sha256(url.encode()).hexdigest()
        return ImageObservationResult(
            message=("Current first-person camera frame (reference RGB). "
                     f"frame_id={image.frame_id!r} ts={image.ts:.3f} "
                     f"sha256={digest[:16]}"),
            metadata={
                "frame_id": image.frame_id,
                "ts": image.ts,
                "width": image.width,
                "height": image.height,
                "format": image.format.value,
                "image_sha256": digest,
                "image_url": url,
                "captured_at": time.time(),
            },
        )
