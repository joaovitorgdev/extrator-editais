import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("EXTRATOR_JWT_SEGREDO", "segredo-de-teste-com-32-caracteres")
if not os.environ.get("EXTRATOR_DB_URL"):
    os.environ["EXTRATOR_DB_URL"] = f"sqlite:///{tempfile.mkdtemp()}/teste.db"

import pytest
from fastapi.testclient import TestClient

from servidor import app as modulo_app
from servidor.banco import Base, Sessao, Usuario, engine
from servidor.extracao import CargoExtraido, EditalExtraido
from servidor.seguranca import hash_senha
from servidor.tarefas import processar

EXTRAIDO = EditalExtraido(
    orgao="Prefeitura de Exemplo",
    banca="Banca Teste",
    uf="mg",
    taxa_inscricao=85.0,
    inscricoes_inicio="2026-12-01",
    inscricoes_fim="2026-12-20",
    data_prova="2027-02-14",
    cargos=[
        CargoExtraido(nome="Analista de Sistemas", vagas=3, salario=5200.0, requisitos="superior em TI"),
        CargoExtraido(nome="Técnico de Informática", vagas=5, salario=2900.0, requisitos="técnico"),
    ],
)


def pdf_com_texto(texto: str) -> bytes:
    """PDF mínimo de uma página, com texto que o pypdf consegue ler."""
    fluxo = f"BT /F1 12 Tf 50 750 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(fluxo) + fluxo + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    saida, posicoes = bytearray(b"%PDF-1.4\n"), []
    for i, obj in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    saida += b"".join(b"%010d 00000 n \n" % p for p in posicoes)
    saida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    return bytes(saida)


class ClienteFalso:
    """Imita client.beta.messages.parse sem rede; guarda as chamadas."""

    def __init__(self, resultado=EXTRAIDO, stop_reason="end_turn", erro: Exception | None = None):
        self.chamadas = []
        self.resultado, self.stop_reason, self.erro = resultado, stop_reason, erro
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.chamadas.append(kwargs)
        if self.erro:
            raise self.erro
        return SimpleNamespace(
            stop_reason=self.stop_reason,
            parsed_output=self.resultado,
            usage=SimpleNamespace(input_tokens=1234, output_tokens=210),
        )


@pytest.fixture(autouse=True)
def banco_limpo():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Sessao() as s:
        s.add_all([
            Usuario(nome="ana", senha_hash=hash_senha("senha-ana"), escopos="editais:ler editais:enviar"),
            Usuario(nome="leo", senha_hash=hash_senha("senha-leo"), escopos="editais:ler"),
        ])
        s.commit()


@pytest.fixture
def cliente_llm():
    return ClienteFalso()


@pytest.fixture
def api(cliente_llm):
    """TestClient em que a fila roda na hora, com o LLM falso."""
    modulo_app.app.dependency_overrides[modulo_app.fila] = lambda: (lambda id_: processar(id_, cliente_llm))
    yield TestClient(modulo_app.app)
    modulo_app.app.dependency_overrides.clear()


def entrar(api, nome: str, senha: str) -> dict:
    resposta = api.post("/token", data={"username": nome, "password": senha})
    assert resposta.status_code == 200, resposta.text
    return {"Authorization": f"Bearer {resposta.json()['access_token']}"}
