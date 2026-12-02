from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from app.modules.backtests.models.orders_aov_artifact import OrdersAovArtifact
from app.modules.backtests.models.quantile_lightgbm import QuantileLightGBMArtifact
from app.modules.backtests.models.weighted_ensemble_artifact import (
    WeightedEnsembleArtifact,
)


@dataclass(frozen=True)
class StoredArtifact:
    relative_path: str
    sha256: str
    metadata: dict[str, Any]


class ArtifactStore:
    M3_FILE_NAMES = ("orders.txt", "aov.txt", "metadata.json")
    M4_FILE_NAMES = ("direct.txt", "orders.txt", "aov.txt", "metadata.json")
    QUANTILE_FILE_NAMES = ("p10.txt", "p50.txt", "p90.txt", "metadata.json")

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
        digest = self._digest(payloads, self.M3_FILE_NAMES)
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
        metadata_path = directory / "metadata.json"
        if not metadata_path.is_file():
            raise ValueError("Artifact file is missing: metadata.json")
        metadata = json.loads(metadata_path.read_text("utf-8"))
        if metadata.get("format") == "lightgbm-text+quantiles-v1":
            names = self.QUANTILE_FILE_NAMES
        elif metadata.get("format") == "lightgbm-text+m4-ensemble-v1":
            names = self.M4_FILE_NAMES
        else:
            names = self.M3_FILE_NAMES
        payloads: dict[str, bytes] = {}
        for name in names:
            path = directory / name
            if not path.is_file():
                raise ValueError(f"Artifact file is missing: {name}")
            payloads[name] = path.read_bytes()
        actual = self._digest(payloads, names)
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

    def write_m4(
        self,
        *,
        artifact_id: int,
        selection_id: int,
        training_key: str,
        dataset_fingerprint: str,
        artifact: WeightedEnsembleArtifact,
        metadata: dict[str, Any],
    ) -> StoredArtifact:
        relative = Path(dataset_fingerprint[:12]) / f"selection-{selection_id}" / (
            f"artifact-{artifact_id}-{training_key[:12]}"
        )
        target = self._safe_path(relative)
        finalized = {
            **metadata,
            "format": "lightgbm-text+m4-ensemble-v1",
            "files": {
                "direct": "direct.txt",
                "orders": "orders.txt",
                "aov": "aov.txt",
            },
            "ensemble_alpha": artifact.alpha,
        }
        payloads = {
            "direct.txt": artifact.direct_model.encode(),
            "orders.txt": artifact.orders_model.encode(),
            "aov.txt": artifact.aov_model.encode(),
            "metadata.json": (
                json.dumps(finalized, sort_keys=True, separators=(",", ":")) + "\n"
            ).encode(),
        }
        digest = self._digest(payloads, self.M4_FILE_NAMES)
        if target.exists():
            self.verify(relative.as_posix(), digest)
        else:
            self.root.mkdir(parents=True, exist_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix=".artifact-", dir=self.root))
            try:
                for name, content in payloads.items():
                    path = temporary / name
                    path.write_bytes(content)
                    with path.open("rb") as stream:
                        os.fsync(stream.fileno())
                temporary.replace(target)
            except Exception:
                if temporary.exists():
                    shutil.rmtree(temporary)
                raise
        return StoredArtifact(relative.as_posix(), digest, finalized)

    def load_m4(
        self, relative_path: str, expected_sha256: str
    ) -> WeightedEnsembleArtifact:
        self.verify(relative_path, expected_sha256)
        directory = self._safe_path(Path(relative_path))
        metadata = json.loads((directory / "metadata.json").read_text("utf-8"))
        return WeightedEnsembleArtifact(
            direct_model=(directory / metadata["files"]["direct"]).read_text("utf-8"),
            orders_model=(directory / metadata["files"]["orders"]).read_text("utf-8"),
            aov_model=(directory / metadata["files"]["aov"]).read_text("utf-8"),
            horizon_days=int(metadata["horizon_days"]),
            alpha=float(metadata["ensemble_alpha"]),
        )

    def load_point(
        self, model_code: str, relative_path: str, expected_sha256: str
    ) -> OrdersAovArtifact | WeightedEnsembleArtifact:
        if model_code == "M3":
            return self.load_m3(relative_path, expected_sha256)
        if model_code == "M4":
            return self.load_m4(relative_path, expected_sha256)
        raise ValueError(f"Unsupported point artifact model: {model_code}")

    def write_quantile(
        self,
        *,
        artifact_id: int,
        selection_id: int,
        training_key: str,
        dataset_fingerprint: str,
        artifact: QuantileLightGBMArtifact,
        metadata: dict[str, Any],
    ) -> StoredArtifact:
        relative = Path(dataset_fingerprint[:12]) / f"selection-{selection_id}" / (
            f"interval-{artifact_id}-{training_key[:12]}"
        )
        target = self._safe_path(relative)
        finalized = {
            **metadata,
            "format": "lightgbm-text+quantiles-v1",
            "files": {"p10": "p10.txt", "p50": "p50.txt", "p90": "p90.txt"},
            "digest_files": list(self.QUANTILE_FILE_NAMES),
        }
        payloads = {
            "p10.txt": artifact.p10_model.encode(),
            "p50.txt": artifact.p50_model.encode(),
            "p90.txt": artifact.p90_model.encode(),
            "metadata.json": (json.dumps(finalized, sort_keys=True, separators=(",", ":")) + "\n").encode(),
        }
        digest = self._digest(payloads, self.QUANTILE_FILE_NAMES)
        if target.exists():
            self.verify(relative.as_posix(), digest)
        else:
            self.root.mkdir(parents=True, exist_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix=".artifact-", dir=self.root))
            try:
                for name, content in payloads.items():
                    path = temporary / name
                    path.write_bytes(content)
                    with path.open("rb") as stream:
                        os.fsync(stream.fileno())
                temporary.replace(target)
            except Exception:
                if temporary.exists():
                    shutil.rmtree(temporary)
                raise
        return StoredArtifact(relative.as_posix(), digest, finalized)

    def load_quantile(
        self, relative_path: str, expected_sha256: str
    ) -> QuantileLightGBMArtifact:
        self.verify(relative_path, expected_sha256)
        directory = self._safe_path(Path(relative_path))
        metadata = json.loads((directory / "metadata.json").read_text("utf-8"))
        return QuantileLightGBMArtifact(
            p10_model=(directory / metadata["files"]["p10"]).read_text("utf-8"),
            p50_model=(directory / metadata["files"]["p50"]).read_text("utf-8"),
            p90_model=(directory / metadata["files"]["p90"]).read_text("utf-8"),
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
    def _digest(cls, payloads: dict[str, bytes], names: tuple[str, ...]) -> str:
        digest = sha256()
        for name in names:
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(payloads[name])
            digest.update(b"\0")
        return digest.hexdigest()
