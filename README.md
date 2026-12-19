<div align="center">

<img src=".github/readme/cabecalho.svg" width="880" alt="Extrator de editais: PDF de concurso entra numa fila Redis/RQ, um worker extrai os dados com saída Pydantic e a busca sai do PostgreSQL." />

</div>

[![CI](https://github.com/joaovitorgdev/extrator-editais/actions/workflows/ci.yml/badge.svg)](https://github.com/joaovitorgdev/extrator-editais/actions/workflows/ci.yml)

API que recebe o PDF de um edital de concurso público e devolve os dados que importam (órgão, banca, UF, datas, taxa e, para cada cargo, vagas e salário) em JSON pesquisável. O processamento é assíncrono: a API responde na hora e um worker faz o trabalho pesado numa fila.

**Problema:** editais são PDFs longos e cada um organiza a informação de um jeito. Achar "quais concursos em MG pagam acima de R$ 5 mil para analista" exige abrir dezenas de arquivos.

*English summary: async FastAPI service that turns public-exam PDF notices into structured data. Upload → Redis/RQ queue → worker (pypdf + Claude structured output validated by Pydantic) → PostgreSQL, with JWT scopes, per-user rate limit, idempotency by file hash, retries with backoff and a CI that runs on SQLite and PostgreSQL.*

## Como funciona

```mermaid
flowchart LR
    C[cliente] -- "POST /editais (PDF)" --> A[API FastAPI]
    A -- "202 + id" --> C
    A -- grava PDF --> DB[(PostgreSQL)]
    A -- enfileira id --> R[(Redis / RQ)]
    R --> W[worker]
    W -- "texto (pypdf)" --> L[Claude: saída Pydantic]
    W -- dados + cargos --> DB
    C -- "GET /editais/{id}  ·  GET /editais?cargo=&uf=&salario_min=" --> A
```

| Peça | O que faz |
|---|---|
| `servidor/app.py` | Login (`/token`), envio, consulta de estado e busca. Limite de 10 MB, só PDF, limite por usuário/hora |
| `servidor/tarefas.py` | Fila RQ com 3 novas tentativas (10 s, 30 s, 90 s) e o trabalho do worker |
| `servidor/extracao.py` | Schema Pydantic do edital e a chamada ao Claude com saída estruturada |
| `servidor/seguranca.py` | JWT com escopos `editais:ler` e `editais:enviar`, senha com scrypt |
| `servidor/banco.py` | Modelos SQLAlchemy 2: usuários, editais e cargos (tabela própria para a busca) |

### Decisões

- **Idempotência pelo hash do arquivo.** O mesmo PDF enviado de novo (ou ao mesmo tempo, por duas requisições) devolve o registro existente com `200` e não chama o modelo outra vez: não paga duas vezes pelo mesmo edital.
- **Erro que repetir não resolve não volta para a fila.** PDF escaneado sem texto, edital grande demais ou recusa do modelo viram `estado: erro` na primeira vez. Queda de rede e erro 5xx sobem a exceção e o RQ tenta de novo; o SDK da Anthropic já repete 429 e 5xx por conta própria.
- **Texto grande é recusado, não cortado.** Cortar o edital esconderia cargos do fim do documento sem aviso.
- **Saída validada.** O modelo devolve um objeto que o Pydantic valida (`client.beta.messages.parse`). Campo que não está no edital vem `null`, por instrução explícita para não inventar.
- **RQ em vez de Celery.** Uma fila, um tipo de trabalho e retry com intervalo: o RQ resolve com menos peças.
- **PDF guardado no banco** (coluna carregada só pelo worker). API e worker não precisam dividir disco.

## Rodar

Com Docker (API, worker, Redis e PostgreSQL):

```bash
cp .env.exemplo .env        # preencha ANTHROPIC_API_KEY e EXTRATOR_JWT_SEGREDO
docker compose up --build   # http://localhost:8000/docs
docker compose exec api python -m servidor.usuarios ana --enviar
```

Uso:

```bash
TOKEN=$(curl -s -d "username=ana&password=..." localhost:8000/token | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" -F "arquivo=@edital.pdf" localhost:8000/editais      # {"id": 1, "estado": "na_fila"}
curl -H "Authorization: Bearer $TOKEN" localhost:8000/editais/1                              # estado e dados
curl -H "Authorization: Bearer $TOKEN" "localhost:8000/editais?cargo=analista&uf=MG&salario_min=5000"
```

## Modelo e custo

Quem roda escolhe o modelo e paga a própria chave da API: o modelo vem de `EXTRATOR_MODELO` (no `.env`). O padrão é `claude-haiku-5-5` (US$ 0,10 por milhão de tokens de entrada, menos de US$ 0,01 por edital típico). Se a avaliação mostrar campos fracos, `claude-opus-5-5` (US$ 4 por milhão) recebe também o fallback automático em caso de recusa. Cada edital grava `tokens_entrada` e `tokens_saida`, então o custo por edital sai de uma consulta SQL.

## Testes

```bash
uv sync && uv run python -m pytest -q
```

23 testes, sem rede: o Claude é trocado por um cliente falso e a fila roda na hora. Cobrem login e escopos, limite de tamanho e de tipo, fluxo completo até a busca, idempotência, limite por hora, PDF sem texto ou corrompido, recusa do modelo, falha de rede, Redis fora do ar no envio, reprocessamento de edital com erro e curinga do LIKE na busca. O CI roda tudo em SQLite e em PostgreSQL, aplica e desfaz as migrações e sobe o `docker compose` completo.

## Limitações e próximos passos

- PDF escaneado (imagem) não é lido: falta OCR.
- **Avaliação:** medir acerto por campo (F1) em 30 editais rotulados à mão, além de custo e tempo por edital. Os campos `tokens_entrada`/`tokens_saida` já são gravados para isso.
- Deploy na AWS, métricas Prometheus e logs em JSON.
- Segurança que fica para depois: qualquer usuário com `editais:ler` lê todos os editais (são documentos públicos); o limite por hora conta sem trava, então envios em paralelo podem passar um pouco dele; `/token` não limita tentativas por IP.
