import anthropic
import httpx2
import pytest
from conftest import ClienteFalso, pdf_com_texto

from servidor.banco import Edital, Sessao
from servidor.extracao import LIMITE_CARACTERES, ExtracaoInvalida, extrair
from servidor.tarefas import processar, texto_do_pdf


def criar_edital(conteudo: bytes) -> int:
    with Sessao() as s:
        edital = Edital(sha256=str(hash(conteudo)), nome_arquivo="e.pdf", pdf=conteudo, usuario_id=1)
        s.add(edital)
        s.commit()
        return edital.id


def estado(edital_id: int) -> tuple[str, str | None]:
    with Sessao() as s:
        edital = s.get(Edital, edital_id)
        return edital.estado, edital.erro


def test_le_texto_do_pdf():
    assert "Concurso 2026" in texto_do_pdf(pdf_com_texto("Concurso 2026"))


def test_pdf_sem_texto_vira_erro_sem_chamar_o_modelo():
    cliente = ClienteFalso()
    edital_id = criar_edital(pdf_com_texto(""))
    processar(edital_id, cliente)
    assert estado(edital_id)[0] == "erro"
    assert "OCR" in estado(edital_id)[1]
    assert cliente.chamadas == []


def test_recusa_do_modelo_vira_erro_sem_nova_tentativa():
    edital_id = criar_edital(pdf_com_texto("edital"))
    processar(edital_id, ClienteFalso(stop_reason="refusal"))  # não levanta: repetir não adianta
    assert estado(edital_id) == ("erro", "ExtracaoInvalida: o modelo recusou o documento")


def test_falha_de_rede_levanta_para_o_rq_tentar_de_novo():
    falha = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
    edital_id = criar_edital(pdf_com_texto("edital"))
    with pytest.raises(anthropic.APIConnectionError):
        processar(edital_id, ClienteFalso(erro=falha))
    assert estado(edital_id)[0] == "erro"  # fora do worker não há próxima tentativa


def test_edital_ja_processado_nao_chama_o_modelo_de_novo():
    cliente = ClienteFalso()
    edital_id = criar_edital(pdf_com_texto("edital"))
    processar(edital_id, cliente)
    processar(edital_id, cliente)
    assert len(cliente.chamadas) == 1


def test_texto_grande_demais_e_recusado_sem_cortar():
    with pytest.raises(ExtracaoInvalida, match="acima do limite"):
        extrair("x" * (LIMITE_CARACTERES + 1), ClienteFalso())


def test_pede_saida_estruturada_e_fallback(monkeypatch):
    import servidor.extracao as extracao

    monkeypatch.setattr(extracao, "MODELO", "claude-opus-5-5")
    cliente = ClienteFalso()
    extrair("edital", cliente)
    chamada = cliente.chamadas[0]
    assert chamada["output_format"].__name__ == "EditalExtraido"
    assert chamada["fallbacks"] == "default"


def test_pdf_corrompido_nao_vai_para_nova_tentativa():
    cliente = ClienteFalso()
    edital_id = criar_edital(b"%PDF-1.4 lixo sem estrutura")
    processar(edital_id, cliente)
    assert estado(edital_id)[0] == "erro"
    assert cliente.chamadas == []


def test_haiku_nao_recebe_fallback(monkeypatch):
    import servidor.extracao as extracao

    monkeypatch.setattr(extracao, "MODELO", "claude-haiku-5-5")
    cliente = ClienteFalso()
    extracao.extrair("edital", cliente)
    assert "fallbacks" not in cliente.chamadas[0]
