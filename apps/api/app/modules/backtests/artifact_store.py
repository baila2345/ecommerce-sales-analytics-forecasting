from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from app.modules.backtests.models.orders_aov_artifact import OrdersAovArtifact


@dataclass(frozen=True)
class StoredArtifact:
    relative_path: str
    sha256: str
    metadata: dict[str, Any]


class ArtifactStore:
    FILE_NAMES = ("orders.txt", "aov.txt", "metadata.json")

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def write_m3(
        self,
        *,
        artifact_id: int,
        selection_id: int,
        training_key: str,
        dataset_fingerprint: str,
        artifact: OrdersAovArtifact,
        metadata: dict[str, Any],
    ) -> StoredArtifact:
        relative = Path(dataset_fingerprint[:12]) / f"selection-{selection_id}" / (
            f"artifact-{artifact_id}-{training_key[:12]}"
        )
        target = self._safe_path(relative)
        finalized_metadata = {
            **metadata,
            "format": "lightgbm-text+m3-metadata-v1",
            "files": {
                "orders": "orders.txt",
                "aov": "aov.txt",
            },
            "orders_model_sha256": sha256(
                artifact.orders_model.encode("utf-8")
            ).hexdigest(),
            "aov_model_sha256": sha256(
                artifact.aov_model.encode("utf-8")
            ).hexdigest(),
        }
        payloads = {
            "orders.txt": artifact.orders_model.encode("utf-8"),
            "aov.txt": artifact.aov_model.encode("utf-8"),
            "metadata.json": (
                json.dumps(
                    finalized_metadata,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            ).encode("utf-8"),
        }
        digest = self._digest(payloads)
        if target.exists():
            stored = self.verify(relative.as_posix(), digest)
            return StoredArtifact(
                relative_path=relative.as_posix(),
                sha256=stored,
                metadata=finalized_metadata,
            )

        self.root.mkdir(parents=True, exist_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".artifact-", dir=self.root))
        try:
            for name, content in payloads.items():
                path = temporary / name
                path.write_bytes(content)
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary.replace(target)
        except Exception:
            if temporary.exists():
                shutil.rmtree(temporary)
            raise
        return StoredArtifact(
            relative_path=relative.as_posix(),
            sha256=digest,
            metadata=finalized_metadata,
        )

    def verify(self, relative_path: str, expected_sha256: str) -> str:
        directory = self._safe_path(Path(relative_path))
        payloads: dict[str, bytes] = {}
        for name in self.FILE_NAMES:
            path = directory / name
            if not path.is_file():
                raise ValueError(f"Artifact file is missing: {name}")
            payloads[name] = path.read_bytes()
        actual = self._digest(payloads)
        if actual != expected_sha256:
            raise ValueError("Artifact checksum does not match persisted metadata")
        return actual

    def load_m3(self, relative_path: str, expected_sha256: str) -> OrdersAovArtifact:
        self.verify(relative_path, expected_sha256)
        directory = self._safe_path(Path(relative_path))
        metadata = json.loads((directory / "metadata.json").read_text("utf-8"))
        return OrdersAovArtifact(
            orders_model=(directory / metadata["files"]["orders"]).read_text("utf-8"),
            aov_model=(directory / metadata["files"]["aov"]).read_text("utf-8"),
            horizon_days=int(metadata["horizon_days"]),
        )

    def _safe_path(self, relative: Path) -> Path:
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Artifact path must be a safe relative path")
        resolved = (self.root / relative).resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ValueError("Artifact path escapes the configured root")
        return resolved

    @classmethod
    def _digest(cls, payloads: dict[str, bytes]) -> str:
        digest = sha256()
        for name in cls.FILE_NAMES:
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(payloads[name])
            digest.update(b"\0")
        return digest.hexdigest()
