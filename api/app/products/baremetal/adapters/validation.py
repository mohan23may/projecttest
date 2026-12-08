"""Validation, attestation and image scanning for bare metal (programme B.2, B.4, B.5, B.6).

All three are mocks here. The real burn-in and NVIDIA validation suite run on the host itself (DCGM diagnostics, NCCL
tests, HPL) and need GPU hardware; measured boot needs TPM or DPU measurements and a verifier; image scanning runs in
the delivery pipeline. Each mock is deterministic and lets tests mark hosts or images as failing.
"""
import hashlib
from typing import Protocol

from .... import config

BURN_IN_CHECKS = ["dcgmi diag -r 3", "gpu-burn 30m", "nccl-tests all_reduce_perf", "memtest", "nvme fio"]
VALIDATION_CHECKS = ["dcgmi diag -r 4", "nccl-tests all_reduce_perf (multi-node)", "hpl", "nvbandwidth", "ib_write_bw"]


class ValidationAdapter(Protocol):
    def burn_in(self, serial: str) -> list[dict]: ...      # [{check, passed, detail}]
    def validate(self, serial: str) -> list[dict]: ...     # NVIDIA validation suite on a host prepared for a tenant


class MockValidation:
    def __init__(self) -> None:
        self.fail_burn_in: set[str] = set()       # serials
        self.fail_validation: set[str] = set()

    @staticmethod
    def _run(checks, failing: bool) -> list[dict]:
        return [{"check": c, "passed": not (failing and i == 0), "detail": "mock result"} for i, c in enumerate(checks)]

    def burn_in(self, serial):
        return self._run(BURN_IN_CHECKS, serial in self.fail_burn_in)

    def validate(self, serial):
        return self._run(VALIDATION_CHECKS, serial in self.fail_validation)


class AttestationAdapter(Protocol):
    def measure(self, serial: str) -> dict: ...   # {pcrs, golden, matches_golden, quote_digest}


GOLDEN_PCRS = {str(i): hashlib.sha256(f"golden-pcr-{i}".encode()).hexdigest() for i in (0, 2, 4, 7)}


class MockAttestation:
    """Measured boot evidence: PCR values compared with the golden values for the baseline firmware."""

    def __init__(self) -> None:
        self.tampered: set[str] = set()

    def measure(self, serial):
        pcrs = dict(GOLDEN_PCRS)
        if serial in self.tampered:
            pcrs["0"] = hashlib.sha256(b"unexpected firmware").hexdigest()
        quote = hashlib.sha256((serial + "".join(pcrs.values())).encode()).hexdigest()
        return {"method": "mock TPM 2.0 quote", "pcrs": pcrs, "golden": GOLDEN_PCRS, "matches_golden": pcrs == GOLDEN_PCRS,
                "quote_digest": quote}


class ImageScanner(Protocol):
    def scan(self, url: str, checksum_sha256: str) -> list[dict]: ...   # findings; empty means passed


class MockImageScanner:
    def __init__(self) -> None:
        self.findings: dict[str, list[dict]] = {}   # checksum -> findings to report

    def scan(self, url, checksum_sha256):
        return list(self.findings.get(checksum_sha256, []))


class NotBuiltValidation:
    def __getattr__(self, name):
        raise NotImplementedError("NVIDIA validation suite and burn-in need GPU hosts with DCGM installed (B.2, B.5)")


class NotBuiltAttestation:
    def __getattr__(self, name):
        raise NotImplementedError("Measured boot needs TPM or DPU measurements from real hosts and a chosen verifier (B.6)")


_validation = _attestation = _scanner = None


def get_validation() -> ValidationAdapter:
    global _validation
    if _validation is None:
        _validation = NotBuiltValidation() if config.BM_VALIDATION_ADAPTER == "nvidia" else MockValidation()
    return _validation


def get_attestation() -> AttestationAdapter:
    global _attestation
    if _attestation is None:
        _attestation = NotBuiltAttestation() if config.BM_ATTESTATION_ADAPTER == "tpm" else MockAttestation()
    return _attestation


def get_scanner() -> ImageScanner:
    global _scanner
    if _scanner is None:
        _scanner = MockImageScanner()
    return _scanner


def reset() -> None:
    global _validation, _attestation, _scanner
    _validation = _attestation = _scanner = None
