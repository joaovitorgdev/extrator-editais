"""Fila (Redis + RQ) e o trabalho que o worker executa."""
import io
import logging
import os

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from redis import Redis
from rq import Callback, Queue, Retry, get_current_job

from servidor.banco import Cargo, Edital, Sessao
from servidor.extracao import ExtracaoInvalida, extrair

log = logging.getLogger("extrator")
REDIS_URL = os.environ.get("EXTRATOR_REDIS_URL", "redis://localhost:6379/0")


def enfileirar(edital_id: int) -> None:
    fila = Queue("editais", connection=Redis.from_url(REDIS_URL))
    fila.enqueue(
        processar,
        edital_id,
        retry=Retry(max=3, interval=[10, 30, 90]),
        job_timeout=300,
        on_failure=Callback(ao_falhar),
    )


def ao_falhar(job, connection, tipo, valor, traceback) -> None:
    """Rede de segurança do RQ (timeout, erro fora do try): o edital não fica preso em 'processando'.
    O RQ chama isto a cada falha, antes de decidir se repete; só a última tentativa marca erro."""
    if job.retries_left:
        return
    with Sessao() as s:
        edital = s.get(Edital, job.args[0])
        if edital is not None and edital.estado != "ok":
            _falhar(s, edital, valor or Exception(str(tipo)))


def texto_do_pdf(conteudo: bytes) -> str:
    try:
        return "\n".join(pagina.extract_text() or "" for pagina in PdfReader(io.BytesIO(conteudo)).pages)
    except PyPdfError as erro:
        raise ExtracaoInvalida(f"PDF ilegível ou protegido: {erro}") from erro


def processar(edital_id: int, cliente=None) -> None:
    with Sessao() as s:
        edital = s.get(Edital, edital_id)
        if edital is None or edital.estado == "ok":  # já processado: não cobra de novo
            return
        edital.estado = "processando"
        s.commit()

        try:
            dados, uso = extrair(texto_do_pdf(edital.pdf), cliente)
            edital.estado, edital.erro = "ok", None
            edital.uf = dados.uf.upper()[:2] if dados.uf else None
            edital.dados = dados.model_dump(mode="json")
            edital.cargos = [Cargo(nome=c.nome[:300], vagas=c.vagas, salario=c.salario) for c in dados.cargos]
            edital.tokens_entrada, edital.tokens_saida = uso["entrada"], uso["saida"]
            s.commit()
        except ExtracaoInvalida as erro:
            _falhar(s, edital, erro)
            return  # repetir não resolve
        except Exception as erro:
            s.rollback()
            job = get_current_job()
            ultima = job is None or not job.retries_left
            _falhar(s, edital, erro, estado="erro" if ultima else "na_fila")
            raise  # o RQ agenda a nova tentativa
        log.info("edital %s ok: %s cargos, %s tokens de entrada", edital_id, len(dados.cargos), uso["entrada"])


def _falhar(s, edital: Edital, erro: Exception, estado: str = "erro") -> None:
    edital.estado, edital.erro = estado, f"{type(erro).__name__}: {erro}"[:500]
    s.commit()
    log.warning("edital %s -> %s: %s", edital.id, estado, edital.erro)
