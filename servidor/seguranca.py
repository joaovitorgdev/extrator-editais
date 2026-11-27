"""Senhas (scrypt da stdlib) e tokens JWT com escopos editais:ler / editais:enviar."""
import hashlib
import hmac
import os
from datetime import timedelta

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from servidor.banco import Usuario, agora

SEGREDO = os.environ.get("EXTRATOR_JWT_SEGREDO", "")
if len(SEGREDO) < 16:
    raise RuntimeError("defina EXTRATOR_JWT_SEGREDO com pelo menos 16 caracteres")
VALIDADE = timedelta(hours=1)

oauth2 = OAuth2PasswordBearer(tokenUrl="token")


def hash_senha(senha: str) -> str:
    sal = os.urandom(16)
    return f"{sal.hex()}${hashlib.scrypt(senha.encode(), salt=sal, n=2**14, r=8, p=1).hex()}"


def confere_senha(senha: str, guardado: str) -> bool:
    sal, esperado = guardado.split("$")
    calculado = hashlib.scrypt(senha.encode(), salt=bytes.fromhex(sal), n=2**14, r=8, p=1).hex()
    return hmac.compare_digest(calculado, esperado)


def criar_token(usuario: Usuario) -> str:
    dados = {"sub": str(usuario.id), "escopos": usuario.escopos.split(), "exp": agora() + VALIDADE}
    return jwt.encode(dados, SEGREDO, algorithm="HS256")


def exigir(escopo: str):
    """Dependência que valida o token e devolve o id do usuário."""

    def dependencia(token: str = Depends(oauth2)) -> int:
        try:
            dados = jwt.decode(token, SEGREDO, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(401, "token inválido ou expirado", headers={"WWW-Authenticate": "Bearer"})
        if escopo not in dados.get("escopos", []):
            raise HTTPException(403, f"falta o escopo {escopo}")
        return int(dados["sub"])

    return dependencia
