"""OpenAPI contract validation against contracts/api/*.yaml for all 5 services."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = REPO_ROOT / "contracts" / "api"

SERVICE_SPECS = [
    ("platform", "platform.yaml", {"DATABASE_URL": "sqlite:///:memory:"}),
    ("anomaly", "anomaly.yaml", {"DATABASE_URL": "sqlite:///:memory:"}),
    (
        "forecast",
        "forecast.yaml",
        {
            "DATABASE_URL": "sqlite:///:memory:",
            "ARTIFACT_DIR": str(REPO_ROOT / "models" / "forecast" / "champion"),
            "JWT_SECRET": "dev_super_secret_key_change_in_prod_32chars",
        },
    ),
    (
        "knowledge",
        "knowledge.yaml",
        {
            "DOCS_DIR": str(REPO_ROOT / "data" / "raw" / "documents"),
            "JWT_SECRET": "dev_super_secret_key_change_in_prod_32chars",
        },
    ),
    (
        "agent",
        "agent.yaml",
        {
            "DATABASE_URL": "sqlite:///:memory:",
            "JWT_SECRET": "dev_super_secret_key_change_in_prod_32chars",
        },
    ),
]


def _load_service_openapi(service_name: str, env_overrides: dict[str, str]) -> dict:
    service_dir = str(REPO_ROOT / "services" / service_name)
    env = dict(os.environ)
    env.update(env_overrides)
    env["PYTHONPATH"] = service_dir
    proc = subprocess.run(
        [sys.executable, "-c", "import json; from app.main import app; print(json.dumps(app.openapi()))"],
        cwd=service_dir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_all_services_conform_to_openapi_contracts():
    only_service = os.getenv("CONTRACT_SERVICE", "").strip().lower()
    specs = [s for s in SERVICE_SPECS if not only_service or s[0] == only_service]
    assert specs, f"Unknown CONTRACT_SERVICE={only_service}"

    for service_name, contract_file, env_overrides in specs:
        contract = yaml.safe_load((CONTRACTS_DIR / contract_file).read_text(encoding="utf-8"))
        actual = _load_service_openapi(service_name, env_overrides)

        contract_paths = contract.get("paths", {})
        actual_paths = actual.get("paths", {})

        for path, methods in contract_paths.items():
            assert path in actual_paths, f"{service_name} missing contract path {path}"
            for method, op_spec in methods.items():
                m_lower = method.lower()
                assert m_lower in actual_paths[path], (
                    f"{service_name} missing method {m_lower.upper()} on {path}"
                )
                actual_responses = actual_paths[path][m_lower].get("responses", {})
                success_codes = [c for c in op_spec.get("responses", {}) if str(c).startswith("2")]
                for sc in success_codes:
                    assert str(sc) in actual_responses, (
                        f"{service_name} {m_lower.upper()} {path} missing {sc} response"
                    )
