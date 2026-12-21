"""
Gera os XMLs SINTÉTICOS da avaliação do agente de normalização
(docs/agente-normalizacao/avaliacao.md). Nada aqui vem de nota real: CNPJs,
razões sociais e chaves de acesso são inventados, e o gerador é determinístico
(semente fixa), então qualquer pessoa da equipe produz os mesmos arquivos.

Uso (a partir de Projeto/):
    python tests/gerar_lote_avaliacao.py            # gera os 3 lotes e verdade.json
    python tests/gerar_lote_avaliacao.py --verificar # confere offline a cobertura máxima possível

Desenho (um lote por "período", para simular uploads em dias diferentes):
  - lote_1 (ago/2026): fornecedor A escreve o nome completo de todos os produtos
    (primeiro vínculo humano de cada um) e fornecedor B escreve abreviado só um
    subconjunto (a IA precisa expandir, e daí saem as primeiras regras).
  - lote_2 (set/2026): fornecedor C escreve tudo abreviado (cobertura possível
    pelo vocabulário aprendido no lote 1), mais produtos novos e repetições.
  - lote_3 (out/2026): estilos parciais de abreviação, produtos novos e repetições.

O tamanho (1KG, 500G...) é fixo por produto e a marca vem escrita na descrição
(marcas de app/contagem/marca.py), para o núcleo de triagem reconhecer a
mesma descrição reescrita pelo vocabulário.

`verdade.json` é o gabarito do revisor automático (app/scripts/revisar_gabarito.py):
descrição normalizada -> produto esperado, e as abreviações corretas. É o que
faz as duas execuções (sombra e ativo) seguirem o MESMO critério de revisão.
"""
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SEMENTE = 20261220
SAIDA = Path(__file__).parent / "fixtures" / "avaliacao_agente"

CLIENTE_CNPJ = "98765432000198"
CLIENTE_NOME = "CLIENTE EXEMPLO LTDA"

FORNECEDORES = {
    "A": ("11222333000181", "DISTRIBUIDORA ALFA LTDA"),
    "B": ("22333444000162", "ATACADO BETA COMERCIO LTDA"),
    "C": ("33444555000143", "FRIGORIFICO GAMA COMERCIAL LTDA"),
    "D": ("44555666000124", "COMERCIAL DELTA EIRELI"),
}

# Abreviações usadas pelos fornecedores: palavra completa -> abreviada.
# Só masculino/singular onde a abreviação seria ambígua (DEFUMADO, BOVINO, SUINO).
ABREVIACOES = {
    "FRANGO": "FRGO",
    "PEITO": "PEIT",
    "LINGUICA": "LING",
    "TOSCANA": "TOSC",
    "CALABRESA": "CALAB",
    "DEFUMADO": "DEFUM",
    "PRESUNTO": "PRES",
    "COZIDO": "COZ",
    "MUSSARELA": "MUSS",
    "HAMBURGUER": "HAMB",
    "BOVINO": "BOV",
    "SUINO": "SUIN",
    "COSTELA": "COSTL",
    "REQUEIJAO": "REQ",
    "CREMOSO": "CREM",
    "MANTEIGA": "MANT",
    "SALSICHA": "SALS",
    "MORTADELA": "MORT",
    "SOBRECOXA": "SOBRECX",
    "ITALIANO": "ITAL",
}

# (id, descrição completa sem a marca e sem o tamanho, marca, NCM, tamanho, preço base, lote em que nasce)
PRODUTOS = [
    ("P01", "PEITO DE FRANGO", "SADIA", "02071400", "1KG", 18.9, 1),
    ("P02", "COXA E SOBRECOXA DE FRANGO", "SEARA", "02071400", "1KG", 12.5, 1),
    ("P03", "LINGUICA TOSCANA", "AURORA", "16010000", "5KG", 21.0, 1),
    ("P04", "LINGUICA CALABRESA DEFUMADO", "SEARA", "16010000", "2KG", 24.5, 1),
    ("P05", "PRESUNTO COZIDO", "PERDIGAO", "16024900", "3KG", 29.9, 1),
    ("P06", "MORTADELA DEFUMADO", "FRIMESA", "16010000", "1KG", 15.2, 1),
    ("P07", "QUEIJO MUSSARELA", "FRIMESA", "04061010", "4KG", 38.0, 1),
    ("P08", "HAMBURGUER BOVINO", "SEARA", "16025000", "672G", 27.6, 1),
    ("P09", "COSTELA SUINO", "AURORA", "02032900", "1KG", 19.4, 1),
    ("P10", "BACON DEFUMADO", "SADIA", "02101900", "1KG", 36.8, 1),
    ("P11", "SALSICHA HOT DOG", "PERDIGAO", "16010000", "3KG", 14.7, 1),
    ("P12", "REQUEIJAO CREMOSO", "BATAVO", "04061010", "1KG", 17.3, 1),
    ("P13", "MANTEIGA COM SAL", "BATAVO", "04051000", "500G", 31.0, 1),
    ("P14", "PATINHO BOVINO", "FRIBOI", "02023000", "1KG", 41.2, 1),
    ("P15", "ACEM BOVINO", "FRIBOI", "02023000", "1KG", 33.5, 1),
    ("P16", "LOMBO SUINO", "SEARA", "02031200", "1KG", 22.8, 1),
    ("P17", "PEITO DE PERU DEFUMADO", "SADIA", "16022000", "2KG", 44.0, 1),
    ("P18", "NUGGETS DE FRANGO", "SEARA", "16023200", "300G", 16.4, 1),
    ("P19", "SALAME ITALIANO", "PERDIGAO", "16010000", "500G", 26.3, 1),
    ("P20", "COXINHA DA ASA DE FRANGO", "AURORA", "02071400", "1KG", 14.1, 1),
    ("P21", "PERNIL SUINO", "AURORA", "02032200", "1KG", 20.9, 1),
    ("P22", "FILE DE PEITO DE FRANGO", "SADIA", "02071400", "1KG", 23.7, 1),
    ("P23", "LINGUICA FRESCAL", "REZENDE", "16010000", "5KG", 19.8, 1),
    ("P24", "PRESUNTO DEFUMADO", "NOBRE", "16024900", "3KG", 32.4, 1),
    # produtos que só aparecem no lote 2
    ("P25", "CARNE MOIDA BOVINO", "FRIBOI", "02023000", "1KG", 29.0, 2),
    ("P26", "BISTECA SUINO", "AURORA", "02032900", "1KG", 21.5, 2),
    ("P27", "SALSICHA VIENA", "SEARA", "16010000", "3KG", 13.9, 2),
    ("P28", "PEITO DE FRANGO DEFUMADO", "NOBRE", "16023200", "1KG", 28.6, 2),
    ("P29", "MANTEIGA SEM SAL", "BATAVO", "04051000", "500G", 31.0, 2),
    ("P30", "PRESUNTO COZIDO FATIADO", "FRIMESA", "16024900", "1KG", 27.2, 2),
    ("P31", "LINGUICA TOSCANA", "SEARA", "16010000", "5KG", 20.4, 2),
    ("P32", "COSTELA BOVINO", "FRIBOI", "02012020", "1KG", 26.9, 2),
    # produtos que só aparecem no lote 3
    ("P33", "REQUEIJAO CREMOSO", "FRIMESA", "04061010", "1KG", 16.8, 3),
    ("P34", "HAMBURGUER BOVINO", "AURORA", "16025000", "672G", 26.1, 3),
    ("P35", "LOMBO SUINO DEFUMADO", "REZENDE", "02101900", "1KG", 25.4, 3),
    ("P36", "SOBRECOXA DE FRANGO", "SADIA", "02071400", "1KG", 11.9, 3),
    ("P37", "MORTADELA COZIDO", "NOBRE", "16010000", "1KG", 14.3, 3),
    ("P38", "BACON COZIDO", "SEARA", "02101900", "1KG", 35.1, 3),
    ("P39", "PEITO DE PERU COZIDO", "PERDIGAO", "16022000", "2KG", 42.3, 3),
    ("P40", "SALAME ITALIANO", "SEARA", "16010000", "500G", 25.8, 3),
]

# Subconjunto do lote 1 em que o fornecedor B escreve abreviado (ensina as primeiras abreviações).
ABREVIADOS_NO_LOTE_1 = {"P01", "P02", "P03", "P05", "P07", "P08", "P09", "P12", "P14", "P16", "P17", "P19"}

# (lote, fornecedor, estilo, produtos do lote) -- estilo: completo, abrev, par, impar.
# "par"/"impar" abreviam só as palavras nas posições pares/ímpares (combinações novas).
NOTAS_POR_FORMA = 3


def descricao(produto, estilo: str) -> str:
    _, base, marca, _, tamanho, _, _ = produto
    palavras = base.split()
    if estilo != "completo":
        resultado = []
        for indice, palavra in enumerate(palavras):
            abreviar = estilo == "abrev" or (estilo == "par" and indice % 2 == 0) or (estilo == "impar" and indice % 2 == 1)
            resultado.append(ABREVIACOES.get(palavra, palavra) if abreviar else palavra)
        palavras = resultado
    return " ".join(palavras + [marca, tamanho])


def formas_do_lote(lote: int):
    """Lista de (produto, fornecedor, estilo) que entram no lote."""
    existentes = [p for p in PRODUTOS if p[6] <= lote]
    formas = []
    if lote == 1:
        formas += [(p, "A", "completo") for p in existentes]
        formas += [(p, "B", "abrev") for p in existentes if p[0] in ABREVIADOS_NO_LOTE_1]
    elif lote == 2:
        antigos = [p for p in existentes if p[6] == 1]
        novos = [p for p in existentes if p[6] == 2]
        formas += [(p, "C", "abrev") for p in antigos]  # cobertura possível pelo vocabulário do lote 1
        formas += [(p, "A", "completo") for p in novos]  # primeira vez: o nome completo vai à IA
        formas += [(p, "B", "abrev") for p in novos[:4]]  # e abreviado, para ensinar mais
        formas += [(p, "A", "completo") for p in antigos[:6]]  # repetição exata (SIM exato)
    else:
        antigos = [p for p in existentes if p[6] < 3]
        novos = [p for p in existentes if p[6] == 3]
        formas += [(p, "D", "par") for p in antigos]
        formas += [(p, "D", "impar") for p in antigos[::2]]
        formas += [(p, "A", "completo") for p in novos]
        formas += [(p, "B", "abrev") for p in novos[:4]]
        formas += [(p, "C", "abrev") for p in antigos[:6]]  # repetição exata do lote 2
    return formas


TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe>
    <infNFe Id="NFe{chave}" versao="4.00">
      <ide>
        <nNF>{numero}</nNF>
        <serie>1</serie>
        <dhEmi>{dh_emi}</dhEmi>
      </ide>
      <emit>
        <CNPJ>{emit_cnpj}</CNPJ>
        <xNome>{emit_nome}</xNome>
      </emit>
      <dest>
        <CNPJ>{dest_cnpj}</CNPJ>
        <xNome>{dest_nome}</xNome>
      </dest>
{itens_xml}      <total>
        <ICMSTot>
          <vNF>{valor_total:.2f}</vNF>
        </ICMSTot>
      </total>
    </infNFe>
  </NFe>
</nfeProc>
"""

ITEM_TEMPLATE = """      <det nItem="{n_item}">
        <prod>
          <cProd>{cprod}</cProd>
          <xProd>{xprod}</xProd>
          <NCM>{ncm}</NCM>
          <CFOP>{cfop}</CFOP>
          <uCom>KG</uCom>
          <qCom>{qcom:.4f}</qCom>
          <vUnCom>{vuncom:.4f}</vUnCom>
          <vProd>{vprod:.2f}</vProd>
        </prod>
      </det>
"""


def chave(lote: int, seq: int, cnpj_emit: str) -> str:
    # 44 dígitos únicos no sistema inteiro. Não é uma chave real nem validável na SEFAZ.
    return f"35{26:02d}{7 + lote:02d}{cnpj_emit}55001{seq:09d}1{seq:08d}0"


def gerar_lote(lote: int, aleatorio: random.Random, seq_inicial: int):
    formas = formas_do_lote(lote)
    # Cada forma aparece em NOTAS_POR_FORMA notas; as notas agrupam itens do mesmo fornecedor.
    por_fornecedor: dict[str, list] = {}
    for produto, fornecedor, estilo in formas:
        por_fornecedor.setdefault(fornecedor, []).extend([(produto, estilo)] * NOTAS_POR_FORMA)

    inicio = datetime(2026, 7 + lote, 1)
    notas = []
    seq = seq_inicial
    for fornecedor, itens in sorted(por_fornecedor.items()):
        aleatorio.shuffle(itens)
        posicao = 0
        while posicao < len(itens):
            quantidade = aleatorio.randint(2, 4)
            grupo = []
            for item in itens[posicao : posicao + quantidade]:
                if item[0][0] not in {i[0][0] for i in grupo}:  # um produto por nota
                    grupo.append(item)
            posicao += quantidade
            seq += 1
            cnpj, nome = FORNECEDORES[fornecedor]
            itens_xml, total = "", 0.0
            for n, (produto, estilo) in enumerate(grupo, start=1):
                qtd = float(aleatorio.randint(5, 40))
                preco = round(produto[5] * aleatorio.uniform(0.95, 1.08), 4)
                itens_xml += ITEM_TEMPLATE.format(
                    n_item=n, cprod=f"{produto[0]}{estilo[0].upper()}", xprod=descricao(produto, estilo),
                    ncm=produto[3], cfop="1102", qcom=qtd, vuncom=preco, vprod=round(qtd * preco, 2),
                )
                total += round(qtd * preco, 2)
            notas.append((seq, TEMPLATE.format(
                chave=chave(lote, seq, cnpj), numero=seq,
                dh_emi=(inicio + timedelta(hours=seq * 5 % 700)).strftime("%Y-%m-%dT%H:%M:%S-03:00"),
                emit_cnpj=cnpj, emit_nome=nome, dest_cnpj=CLIENTE_CNPJ, dest_nome=CLIENTE_NOME,
                itens_xml=itens_xml, valor_total=total,
            )))
    return notas, seq


def normalizar(texto: str) -> str:
    from app.contagem import triagem_nucleo as nucleo
    return nucleo.normalizar(texto)


def montar_verdade() -> dict:
    """Gabarito: descrição normalizada -> produto esperado (nome de referência sem tamanho, com marca)."""
    produtos = {p[0]: {"nome": f"{p[1]} {p[2]}", "marca": p[2], "ncm": p[3], "lote_de_origem": p[6]} for p in PRODUTOS}
    descricoes: dict[str, dict] = {}
    for lote in (1, 2, 3):
        for produto, fornecedor, estilo in formas_do_lote(lote):
            texto = normalizar(descricao(produto, estilo))
            registro = descricoes.setdefault(texto, {"produto": produto[0], "lotes": [], "estilo": estilo})
            if lote not in registro["lotes"]:
                registro["lotes"].append(lote)
    return {
        "aviso": "Dados sintéticos gerados por tests/gerar_lote_avaliacao.py. Não há nota real aqui.",
        "produtos": produtos,
        "descricoes": descricoes,
        "abreviacoes": {abreviada: completa for completa, abreviada in ABREVIACOES.items()},
    }


def gerar():
    aleatorio = random.Random(SEMENTE)
    seq = 0
    for lote in (1, 2, 3):
        destino = SAIDA / f"lote_{lote}"
        destino.mkdir(parents=True, exist_ok=True)
        for antigo in destino.glob("nfe_*.xml"):
            antigo.unlink()
        notas, seq = gerar_lote(lote, aleatorio, seq)
        for numero, (_, xml) in enumerate(notas, start=1):
            (destino / f"nfe_{numero:03d}.xml").write_text(xml, encoding="utf-8")
        print(f"lote_{lote}: {len(notas)} notas em {destino}")
    verdade = montar_verdade()
    (SAIDA / "verdade.json").write_text(json.dumps(verdade, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"gabarito: {len(verdade['descricoes'])} descrições distintas, {len(verdade['produtos'])} produtos")
    print(f"CNPJ do cliente a usar no upload: {CLIENTE_CNPJ}")


def verificar():
    """Cobertura MÁXIMA possível pelo vocabulário (todas as regras corretas ativas), sem banco nem IA.

    Para cada descrição abreviada de um lote, reescreve com as regras e vê se o texto cai numa descrição já
    vista (de lote anterior). Isso é um teto do que o agente pode cobrir, não uma medida do agente."""
    from app.agente.estado import RegraVocab
    from app.agente.vocabulario import aplicar_vocabulario
    from app.contagem.marca import marca_na_descricao

    verdade = montar_verdade()
    regras = [RegraVocab(i, de, para) for i, (de, para) in enumerate(verdade["abreviacoes"].items(), start=1)]
    vistas: set[str] = set()
    for lote in (1, 2, 3):
        chaves = {normalizar(descricao(p, e)) for p, _, e in formas_do_lote(lote)}
        exatas = chaves & vistas
        por_vocabulario = {
            c for c in chaves - vistas if normalizar(aplicar_vocabulario(c, regras)[0]) in vistas
        }
        print(f"lote {lote}: {len(chaves)} chaves, {len(exatas)} repetidas exatas, "
              f"{len(por_vocabulario)} cobríveis por vocabulário, {len(chaves - exatas - por_vocabulario)} só pela IA")
        vistas |= chaves
    sem_marca = [p[0] for p in PRODUTOS if marca_na_descricao(descricao(p, "completo")) is None]
    print("produtos cuja marca o sistema não reconhece na descrição:", sem_marca or "nenhum")


if __name__ == "__main__":
    verificar() if "--verificar" in sys.argv else gerar()
