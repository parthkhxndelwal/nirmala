from sora_agent.cli import main


def test_text_command(tmp_invoice, capsys):
    assert main(["text", str(tmp_invoice)]) == 0
    out = capsys.readouterr().out
    assert "--- PAGE 1 ---" in out and "INV-2026-0042" in out
