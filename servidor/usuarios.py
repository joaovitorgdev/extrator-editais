"""Cria usuário pela linha de comando: python -m servidor.usuarios <nome> [--enviar]"""
import argparse
import getpass

from servidor.banco import Sessao, Usuario
from servidor.seguranca import hash_senha

if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("nome")
    args.add_argument("--enviar", action="store_true", help="permite enviar editais, não só consultar")
    opcoes = args.parse_args()
    senha = getpass.getpass("senha: ")
    escopos = "editais:ler editais:enviar" if opcoes.enviar else "editais:ler"
    with Sessao() as s:
        s.add(Usuario(nome=opcoes.nome, senha_hash=hash_senha(senha), escopos=escopos))
        s.commit()
    print(f"usuário {opcoes.nome} criado ({escopos})")
