"""Roteiro da avaliação do agente de normalização, via API (só biblioteca padrão).

Roda contra qualquer ambiente (o do agente em `ativo` e o da linha de base em `sombra`) com o MESMO critério de
revisão: um revisor automático que decide pelo gabarito `tests/fixtures/avaliacao_agente/verdade.json`, no lugar
de uma pessoa. Isso é uma simplificação declarada no relatório: ele nunca erra o que o gabarito sabe, então o
acerto medido separa o que a IA e a regra propõem, não o julgamento humano.

Credenciais: `--email` e a variável de ambiente `AVALIACAO_SENHA` (a senha não vai na linha de comando).
O usuário precisa ser administrador (ativar regra é rota de administrador).

    python -m app.scripts.avaliar_agente --api http://localhost:8000 --email a@b.com caso
    python -m app.scripts.avaliar_agente ... --caso 1 enviar --lote 1
    python -m app.scripts.avaliar_agente ... --caso 1 normalizar
    python -m app.scripts.avaliar_agente ... --caso 1 revisar          # sugestões pendentes, pelo gabarito
    python -m app.scripts.avaliar_agente ... --caso 1 regras           # regras propostas, pelo gabarito
    python -m app.scripts.medir_normalizacao agente --cliente-caso-id 1   # no container, depois de cada rodada

Use AGENTE_DISPARO=manual nos dois ambientes: o disparo automático abriria um segundo ciclo por upload e
tiraria o controle do roteiro. A saída não traz descrições nem nomes de produto.
"""

import argparse
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from app.contagem import triagem_nucleo as nucleo

PASTA_DADOS = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "avaliacao_agente"
CNPJ_CLIENTE = "98765432000198"
PALAVRAS_VAZIAS = {"DE", "DA", "DO", "E", "A"}


class ErroHttp(Exception):
    def __init__(self, status: int, corpo: object):
        super().__init__(f"HTTP {status}: {corpo}")
        self.status = status
        self.corpo = corpo


class Cliente:
    def __init__(self, base: str, email: str, senha: str):
        self.base = base.rstrip("/")
        self.token: str | None = None
        dados = urllib.parse.urlencode({"username": email, "password": senha}).encode()
        resposta = self._enviar("POST", "/api/auth/jwt/login", dados, {"Content-Type": "application/x-www-form-urlencoded"})
        self.token = resposta["access_token"]

    def _enviar(self, metodo: str, caminho: str, corpo: bytes | None = None, cabecalhos: dict | None = None):
        cabecalhos = {"X-Requested-With": "XMLHttpRequest", **(cabecalhos or {})}
        if self.token:
            cabecalhos["Authorization"] = f"Bearer {self.token}"
        pedido = urllib.request.Request(self.base + caminho, data=corpo, headers=cabecalhos, method=metodo)
        try:
            with urllib.request.urlopen(pedido, timeout=300) as resposta:
                bruto = resposta.read()
        except urllib.error.HTTPError as erro:
            bruto = erro.read()
            try:
                detalhe = json.loads(bruto).get("detail", bruto.decode("utf-8", "replace"))
            except ValueError:
                detalhe = bruto.decode("utf-8", "replace")
            raise ErroHttp(erro.code, detalhe) from None
        return json.loads(bruto) if bruto else None

    def get(self, caminho: str, **consulta):
        if consulta:
            caminho += "?" + urllib.parse.urlencode({k: v for k, v in consulta.items() if v is not None})
        return self._enviar("GET", caminho)

    def post(self, caminho: str, corpo: object | None = None):
        dados = json.dumps(corpo if corpo is not None else {}).encode()
        return self._enviar("POST", caminho, dados, {"Content-Type": "application/json"})

    def upload(self, caso_id: int, arquivos: list[Path]):
        limite = f"----avaliacao{uuid.uuid4().hex}"
        partes = []
        for nome, valor in (("cliente_caso_id", str(caso_id)), ("cnpj_cliente", CNPJ_CLIENTE)):
            partes.append(
                f'--{limite}\r\nContent-Disposition: form-data; name="{nome}"\r\n\r\n{valor}\r\n'.encode()
            )
        for arquivo in arquivos:
            tipo = mimetypes.guess_type(arquivo.name)[0] or "application/xml"
            partes.append(
                (
                    f'--{limite}\r\nContent-Disposition: form-data; name="arquivos"; filename="{arquivo.name}"\r\n'
                    f"Content-Type: {tipo}\r\n\r\n"
                ).encode()
                + arquivo.read_bytes()
                + b"\r\n"
            )
        partes.append(f"--{limite}--\r\n".encode())
        return self._enviar(
            "POST", "/api/notas/upload", b"".join(partes), {"Content-Type": f"multipart/form-data; boundary={limite}"}
        )


def carregar_verdade() -> dict:
    return json.loads((PASTA_DADOS / "verdade.json").read_text(encoding="utf-8"))


def chave_de_nome(texto: str) -> frozenset[str]:
    """Palavras do nome sem as vazias: 'PEITO DE FRANGO SADIA' e 'FRANGO PEITO SADIA' são o mesmo produto."""
    return frozenset(p for p in nucleo.normalizar(texto).split() if p not in PALAVRAS_VAZIAS)


def listar_tudo(cliente: Cliente, caminho: str, **consulta) -> list[dict]:
    itens, offset = [], 0
    while True:
        pagina = cliente.get(caminho, limit=200, offset=offset, **consulta)
        itens += pagina["itens"]
        offset += 200
        if offset >= pagina["total"] or not pagina["itens"]:
            return itens


def cmd_caso(cliente: Cliente, args) -> None:
    caso = cliente.post(
        "/api/casos",
        {"nome_cliente": "Avaliacao do agente (dados sinteticos)", "identificacao_caso": args.nome, "cnpj_cliente": CNPJ_CLIENTE},
    )
    print(f"caso criado: cliente_caso_id={caso['id']}")


def cmd_enviar(cliente: Cliente, args) -> None:
    arquivos = sorted((PASTA_DADOS / f"lote_{args.lote}").glob("nfe_*.xml"))
    if not arquivos:
        sys.exit(f"Sem XMLs em {PASTA_DADOS / f'lote_{args.lote}'}. Rode tests/gerar_lote_avaliacao.py.")
    resposta = cliente.upload(args.caso, arquivos)
    lote_id = resposta["lote_id"]
    while True:
        progresso = cliente.get(f"/api/notas/lotes/{lote_id}")
        if progresso["concluidos"] >= progresso["total_arquivos"]:
            break
        time.sleep(2)
    print(
        f"lote {args.lote}: {progresso['total_arquivos']} arquivos enviados, "
        f"{progresso['concluidos']} processados, {progresso['com_erro']} com erro"
    )


def cmd_normalizar(cliente: Cliente, args) -> None:
    task = cliente.post("/api/produtos/normalizar", {"cliente_caso_id": args.caso})["task_id"]
    while True:
        estado = cliente.get(f"/api/produtos/normalizar/{task}/status", cliente_caso_id=args.caso)
        if estado["status"] in {"SUCCESS", "FAILURE", "REVOKED"}:
            break
        time.sleep(3)
    resultado = estado.get("resultado") or {}
    campos = ("status", "descricoes_unicas", "itens_pendentes", "total_lotes", "sugestoes_criadas", "sugestoes_regra")
    print("normalização:", {c: resultado.get(c) for c in campos if c in resultado})


def cmd_revisar(cliente: Cliente, args) -> None:
    verdade = carregar_verdade()
    esperado_por_descricao = {
        descricao: chave_de_nome(verdade["produtos"][registro["produto"]]["nome"])
        for descricao, registro in verdade["descricoes"].items()
    }
    canonicos = {
        c["id"]: chave_de_nome(c["nome_canonico"]) for c in listar_tudo(cliente, "/api/produtos/canonicos", cliente_caso_id=args.caso)
    }
    pendentes = listar_tudo(cliente, "/api/produtos/sugestoes", cliente_caso_id=args.caso, status="pendente")

    a_confirmar: list[int] = []
    contagem = {"confirmadas": 0, "corrigidas": 0, "rejeitadas": 0, "fora_do_gabarito": 0}
    por_origem: dict[str, dict[str, int]] = {}
    for sugestao in pendentes:
        esperado = esperado_por_descricao.get(nucleo.normalizar(sugestao["descricao_original"]))
        origem = por_origem.setdefault(sugestao["origem"], {"confirmadas": 0, "corrigidas": 0, "rejeitadas": 0})
        if esperado is None:
            contagem["fora_do_gabarito"] += 1
            continue
        if canonicos.get(sugestao["produto_canonico_sugerido_id"]) == esperado:
            a_confirmar.append(sugestao["id"])
            origem["confirmadas"] += 1
            continue
        # "Corrigir" quando o produto certo existe (a revisão fica determinada, ver R2-F1), senão rejeitar.
        destino = next((cid for cid, chave in canonicos.items() if chave == esperado), None)
        id_sugestao = sugestao["id"]
        if destino is not None:
            cliente.post(f"/api/produtos/sugestoes/{id_sugestao}/corrigir", {"produto_canonico_id": destino})
            origem["corrigidas"] += 1
        else:
            cliente.post(f"/api/produtos/sugestoes/{id_sugestao}/rejeitar", {})
            origem["rejeitadas"] += 1

    for inicio in range(0, len(a_confirmar), 200):  # a confirmação em lote é a que a tela usa
        resultado = cliente.post("/api/produtos/sugestoes/lote/confirmar", {"ids": a_confirmar[inicio : inicio + 200]})
        falhas = [r for r in resultado["resultados"] if r["status"] == "erro"]
        if falhas:
            print(f"AVISO: {len(falhas)} confirmação(ões) em lote recusada(s)")
    for chave_contagem in ("confirmadas", "corrigidas", "rejeitadas"):
        contagem[chave_contagem] = sum(o[chave_contagem] for o in por_origem.values())
    print("revisão pelo gabarito:", contagem, "por origem:", por_origem)


def cmd_regras(cliente: Cliente, args) -> None:
    abreviacoes = {nucleo.normalizar(a): nucleo.normalizar(c) for a, c in carregar_verdade()["abreviacoes"].items()}
    propostas = listar_tudo(cliente, "/api/agente/vocabulario", cliente_caso_id=args.caso, status="proposta")
    resumo = {"ativadas": 0, "rejeitadas_fora_do_gabarito": 0, "rejeitadas_por_conflito": 0}
    for regra in propostas:
        if abreviacoes.get(regra["termo_origem"]) != regra["termo_destino"]:
            cliente.post(
                f"/api/agente/vocabulario/{regra['id']}/rejeitar",
                {"motivo": "Par fora da tabela de abreviações do gabarito da avaliação."},
            )
            resumo["rejeitadas_fora_do_gabarito"] += 1
            continue
        cliente.post(f"/api/agente/vocabulario/{regra['id']}/previa")
        try:
            cliente.post(f"/api/agente/vocabulario/{regra['id']}/ativar")
            resumo["ativadas"] += 1
        except ErroHttp as erro:
            if erro.status != 409:
                raise
            cliente.post(
                f"/api/agente/vocabulario/{regra['id']}/rejeitar",
                {"motivo": "A prévia encontrou conflito com itens já vinculados."},
            )
            resumo["rejeitadas_por_conflito"] += 1
    print("regras propostas:", len(propostas), resumo)


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    analisador.add_argument("--api", default="http://localhost:8000")
    analisador.add_argument("--email", required=True)
    analisador.add_argument("--caso", type=int, help="cliente_caso_id (não vale para o subcomando 'caso')")
    sub = analisador.add_subparsers(dest="comando", required=True)
    criar = sub.add_parser("caso", help="cria o caso da avaliação")
    criar.add_argument("--nome", default="avaliacao")
    enviar = sub.add_parser("enviar", help="envia os XMLs de um lote e espera o processamento")
    enviar.add_argument("--lote", type=int, choices=(1, 2, 3), required=True)
    sub.add_parser("normalizar", help="dispara a normalização (o botão da tela) e espera terminar")
    sub.add_parser("revisar", help="revisa as sugestões pendentes pelo gabarito")
    sub.add_parser("regras", help="ativa ou rejeita as regras propostas pelo gabarito")
    args = analisador.parse_args(argv)

    senha = os.environ.get("AVALIACAO_SENHA")
    if not senha:
        sys.exit("Defina a variável de ambiente AVALIACAO_SENHA.")
    if args.comando != "caso" and not args.caso:
        sys.exit("Informe --caso.")
    cliente = Cliente(args.api, args.email, senha)
    {"caso": cmd_caso, "enviar": cmd_enviar, "normalizar": cmd_normalizar, "revisar": cmd_revisar, "regras": cmd_regras}[
        args.comando
    ](cliente, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
