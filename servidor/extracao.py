"""Texto do edital -> dados estruturados, com o Claude e saída validada por Pydantic."""
import os
from datetime import date

import anthropic
from pydantic import BaseModel, Field

MODELO = os.environ.get("EXTRATOR_MODELO", "claude-haiku-5-5")  # o mais barato; troque se a avaliação pedir
LIMITE_CARACTERES = 400_000  # ~100 mil tokens; acima disso recusa em vez de cortar o texto

SISTEMA = """Você extrai dados de editais de concursos e processos seletivos públicos brasileiros.
Use só o que está escrito no edital. Se um campo não aparece ou é ambíguo, devolva null: nunca invente.
Valores em reais viram número (R$ 1.234,56 -> 1234.56). Datas no formato AAAA-MM-DD.
Liste cada cargo uma vez, somando as vagas de ampla concorrência e reservadas."""


class CargoExtraido(BaseModel):
    nome: str
    vagas: int | None = Field(description="total de vagas do cargo; null se o edital não informa")
    salario: float | None = Field(description="remuneração inicial em reais")
    requisitos: str | None = Field(description="escolaridade e requisitos, resumidos")


class EditalExtraido(BaseModel):
    orgao: str
    banca: str | None = Field(description="organizadora do concurso, ex.: Cebraspe, FGV")
    uf: str | None = Field(description="sigla da UF do órgão, ex.: MG; null se nacional")
    taxa_inscricao: float | None
    inscricoes_inicio: date | None
    inscricoes_fim: date | None
    data_prova: date | None
    cargos: list[CargoExtraido]


class ExtracaoInvalida(Exception):
    """Erro que não adianta repetir (PDF sem texto, grande demais, recusa do modelo)."""


def extrair(texto: str, cliente: anthropic.Anthropic | None = None) -> tuple[EditalExtraido, dict]:
    if not texto.strip():
        raise ExtracaoInvalida("PDF sem texto extraível (provavelmente escaneado; OCR não é suportado)")
    if len(texto) > LIMITE_CARACTERES:
        raise ExtracaoInvalida(f"edital com {len(texto)} caracteres, acima do limite de {LIMITE_CARACTERES}")

    cliente = cliente or anthropic.Anthropic()
    # se o modelo recusar, a API tenta outro na mesma chamada; o Haiku não tem esse recurso
    fallback = {} if "haiku" in MODELO else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    resposta = cliente.beta.messages.parse(
        model=MODELO,
        max_tokens=8000,
        system=SISTEMA,
        messages=[{"role": "user", "content": f"<edital>\n{texto}\n</edital>"}],
        output_format=EditalExtraido,
        **fallback,
    )
    if resposta.stop_reason == "refusal":
        raise ExtracaoInvalida("o modelo recusou o documento")
    if resposta.stop_reason == "max_tokens" or resposta.parsed_output is None:
        raise ExtracaoInvalida("resposta incompleta do modelo")
    uso = {"entrada": resposta.usage.input_tokens, "saida": resposta.usage.output_tokens}
    return resposta.parsed_output, uso
