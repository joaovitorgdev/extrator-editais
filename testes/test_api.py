from conftest import entrar, pdf_com_texto

from servidor import app as modulo_app

PDF = pdf_com_texto("EDITAL 01/2026 Prefeitura de Exemplo - Analista de Sistemas")


def enviar(api, cabecalho, conteudo=PDF, nome="edital.pdf"):
    return api.post("/editais", headers=cabecalho, files={"arquivo": (nome, conteudo, "application/pdf")})


def test_login_com_senha_errada_da_401(api):
    assert api.post("/token", data={"username": "ana", "password": "errada"}).status_code == 401


def test_sem_token_da_401(api):
    assert api.get("/editais").status_code == 401


def test_token_adulterado_da_401(api):
    assert api.get("/editais", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_leitor_nao_pode_enviar(api):
    assert enviar(api, entrar(api, "leo", "senha-leo")).status_code == 403


def test_recusa_arquivo_que_nao_e_pdf(api):
    resposta = enviar(api, entrar(api, "ana", "senha-ana"), conteudo=b"ola", nome="a.txt")
    assert resposta.status_code == 415


def test_recusa_pdf_grande(api, monkeypatch):
    monkeypatch.setattr(modulo_app, "LIMITE_PDF", 100)
    assert enviar(api, entrar(api, "ana", "senha-ana")).status_code == 413


def test_fluxo_completo_envio_consulta_e_busca(api, cliente_llm):
    ana = entrar(api, "ana", "senha-ana")
    resposta = enviar(api, ana)
    assert resposta.status_code == 202
    edital_id = resposta.json()["id"]

    leo = entrar(api, "leo", "senha-leo")
    edital = api.get(f"/editais/{edital_id}", headers=leo).json()
    assert edital["estado"] == "ok"
    assert edital["dados"]["orgao"] == "Prefeitura de Exemplo"
    assert edital["dados"]["data_prova"] == "2027-02-14"
    assert "Analista de Sistemas" in cliente_llm.chamadas[0]["messages"][0]["content"]

    achados = api.get("/editais", params={"cargo": "analista", "uf": "MG", "salario_min": 5000}, headers=leo).json()
    assert [(a["cargo"], a["vagas"], a["salario"]) for a in achados] == [("Analista de Sistemas", 3, 5200.0)]
    assert api.get("/editais", params={"uf": "SP"}, headers=leo).json() == []


def test_mesmo_pdf_nao_processa_duas_vezes(api, cliente_llm):
    ana = entrar(api, "ana", "senha-ana")
    primeiro = enviar(api, ana)
    segundo = enviar(api, ana, nome="copia.pdf")
    assert segundo.status_code == 200
    assert segundo.json() == {"id": primeiro.json()["id"], "estado": "ok", "duplicado": True}
    assert len(cliente_llm.chamadas) == 1


def test_limite_por_hora(api, monkeypatch):
    monkeypatch.setattr(modulo_app, "LIMITE_POR_HORA", 1)
    ana = entrar(api, "ana", "senha-ana")
    assert enviar(api, ana).status_code == 202
    assert enviar(api, ana, conteudo=pdf_com_texto("outro edital")).status_code == 429


def test_edital_inexistente_da_404(api):
    assert api.get("/editais/999", headers=entrar(api, "leo", "senha-leo")).status_code == 404


def test_reenviar_edital_com_erro_processa_de_novo(api, cliente_llm):
    ana = entrar(api, "ana", "senha-ana")
    cliente_llm.stop_reason = "refusal"
    edital_id = enviar(api, ana).json()["id"]
    assert api.get(f"/editais/{edital_id}", headers=ana).json()["estado"] == "erro"

    cliente_llm.stop_reason = "end_turn"
    resposta = enviar(api, ana)
    assert resposta.status_code == 202 and resposta.json()["reprocessando"] is True
    assert api.get(f"/editais/{edital_id}", headers=ana).json()["estado"] == "ok"


def test_fila_fora_do_ar_da_503_e_o_reenvio_funciona(api):
    def fila_quebrada(_):
        raise ConnectionError("redis fora")

    modulo_app.app.dependency_overrides[modulo_app.fila] = lambda: fila_quebrada
    ana = entrar(api, "ana", "senha-ana")
    assert enviar(api, ana).status_code == 503
    modulo_app.app.dependency_overrides[modulo_app.fila] = lambda: (lambda _id: None)
    assert enviar(api, ana).json()["reprocessando"] is True


def test_content_length_grande_e_recusado_antes_do_upload(api):
    cabecalho = {**entrar(api, "ana", "senha-ana"), "Content-Length": str(50 * 1024 * 1024)}
    assert api.post("/editais", headers=cabecalho, content=b"x").status_code == 413


def test_busca_trata_curinga_do_like_como_texto(api):
    ana = entrar(api, "ana", "senha-ana")
    enviar(api, ana)
    assert api.get("/editais", params={"cargo": "%"}, headers=ana).json() == []
