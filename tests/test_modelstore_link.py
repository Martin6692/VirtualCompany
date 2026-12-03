from types import SimpleNamespace

from virtualcompany.common.modelstore import import_model, sha256_file


def test_import_verlinkt_statt_kopiert(tmp_path, monkeypatch):
    model = tmp_path / "m.gguf"
    model.write_bytes(b"GGUF-test")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "ollama"))
    assert import_model(model, "m", runner=lambda *a, **k: SimpleNamespace(returncode=0))
    blob = tmp_path / "ollama" / "blobs" / f"sha256-{sha256_file(model)}"
    assert blob.samefile(model)
