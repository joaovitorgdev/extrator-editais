"""API: login, envio do PDF (vai para a fila), estado do processamento e busca por cargo."""
import hashlib
import os
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from servidor.banco import Cargo, Edital, Sessao, Usuario, agora
from servidor.seguranca import confere_senha, criar_token, exigir, hash_senha
from servidor.tarefas import enfileirar

LIMITE_PDF = 10 * 1024 * 1024
LIMITE_POR_HORA = int(os.environ.get("EXTRATOR_LIMITE_POR_HORA", "20"))
HASH_FALSO = hash_senha("senha-que-ninguem-usa")

app = FastAPI(title="Extrator de editais", version="0.1.0")


@app.middleware("http")
async def recusa_corpo_grande(request: Request, chamar_proximo):
    """Recusa pelo Content-Length antes de o Starlette gravar o upload inteiro em disco.
    Envio chunked sem Content-Length passa: o proxy (nginx client_max_body_size) fecha essa porta."""
    tamanho = request.headers.get("content-length", "")
    if tamanho.isdigit() and int(tamanho) > LIMITE_PDF + 64 * 1024:
        return JSONResponse({"detail": "PDF acima de 10 MB"}, status_code=413)
    return await chamar_proximo(request)


def sessao():
    with Sessao() as s:
        yield s


def fila():
    return enfileirar


Banco = Annotated[Session, Depends(sessao)]


@app.get("/saude")
def saude() -> dict:
    return {"ok": True}


@app.post("/token")
def token(form: Annotated[OAuth2PasswordRequestForm, Depends()], s: Banco) -> dict:
    usuario = s.scalar(select(Usuario).where(Usuario.nome == form.username))
    # sem usuário, confere contra um hash qualquer: o tempo de resposta não revela quem existe
    if not confere_senha(form.password, usuario.senha_hash if usuario else HASH_FALSO) or usuario is None:
        raise HTTPException(401, "usuário ou senha incorretos")
    return {"access_token": criar_token(usuario), "token_type": "bearer"}


@app.post("/editais", status_code=202)
def enviar(
    arquivo: UploadFile,
    response: Response,
    s: Banco,
    usuario_id: Annotated[int, Depends(exigir("editais:enviar"))],
    enfileirar_job=Depends(fila),
) -> dict:
    conteudo = arquivo.file.read(LIMITE_PDF + 1)
    if len(conteudo) > LIMITE_PDF:
        raise HTTPException(413, "PDF acima de 10 MB")
    if not conteudo.startswith(b"%PDF-"):
        raise HTTPException(415, "envie um arquivo PDF")

    sha = hashlib.sha256(conteudo).hexdigest()
    existente = s.scalar(select(Edital).where(Edital.sha256 == sha))
    if existente and existente.estado == "erro":  # reenviar um edital que falhou tenta de novo
        existente.estado, existente.erro = "na_fila", None
        s.commit()
        _enfileirar_ou_503(s, existente, enfileirar_job)
        return {"id": existente.id, "estado": existente.estado, "reprocessando": True}
    if existente:
        response.status_code = 200
        return {"id": existente.id, "estado": existente.estado, "duplicado": True}

    uma_hora_atras = agora() - timedelta(hours=1)
    # ponytail: contagem sem trava; requisições paralelas podem passar do limite. Se pesar, INCR+EXPIRE no Redis.
    recentes = s.scalar(
        select(func.count()).where(Edital.usuario_id == usuario_id, Edital.criado_em >= uma_hora_atras)
    )
    if recentes >= LIMITE_POR_HORA:
        raise HTTPException(429, f"limite de {LIMITE_POR_HORA} editais por hora")

    edital = Edital(sha256=sha, nome_arquivo=(arquivo.filename or "edital.pdf")[:255], pdf=conteudo, usuario_id=usuario_id)
    s.add(edital)
    try:
        s.commit()
    except IntegrityError:  # o mesmo PDF chegou ao mesmo tempo por outra requisição
        s.rollback()
        existente = s.scalar(select(Edital).where(Edital.sha256 == sha))
        response.status_code = 200
        return {"id": existente.id, "estado": existente.estado, "duplicado": True}

    _enfileirar_ou_503(s, edital, enfileirar_job)
    return {"id": edital.id, "estado": edital.estado}


def _enfileirar_ou_503(s: Session, edital: Edital, enfileirar_job) -> None:
    try:
        enfileirar_job(edital.id)
    except Exception:  # Redis fora do ar: marca erro para o reenvio do mesmo PDF tentar de novo
        edital.estado, edital.erro = "erro", "fila indisponível no envio"
        s.commit()
        raise HTTPException(503, "fila indisponível, tente de novo em instantes")
    s.refresh(edital)


@app.get("/editais/{edital_id}")
def consultar(edital_id: int, s: Banco, _: Annotated[int, Depends(exigir("editais:ler"))]) -> dict:
    edital = s.get(Edital, edital_id)
    if edital is None:
        raise HTTPException(404, "edital não encontrado")
    return {"id": edital.id, "arquivo": edital.nome_arquivo, "estado": edital.estado, "erro": edital.erro, "dados": edital.dados}


@app.get("/editais")
def buscar(
    s: Banco,
    _: Annotated[int, Depends(exigir("editais:ler"))],
    cargo: str | None = None,
    uf: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
    salario_min: Annotated[float | None, Query(ge=0)] = None,
    limite: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[dict]:
    consulta = select(Cargo, Edital).join(Edital).where(Edital.estado == "ok")
    if cargo:
        consulta = consulta.where(Cargo.nome.icontains(cargo, autoescape=True))
    if uf:
        consulta = consulta.where(Edital.uf == uf.upper())
    if salario_min is not None:
        consulta = consulta.where(Cargo.salario >= salario_min)
    linhas = s.execute(consulta.order_by(Cargo.salario.desc().nulls_last()).limit(limite)).all()
    return [
        {"edital_id": e.id, "orgao": e.dados["orgao"], "uf": e.uf, "cargo": c.nome, "vagas": c.vagas, "salario": c.salario}
        for c, e in linhas
    ]
