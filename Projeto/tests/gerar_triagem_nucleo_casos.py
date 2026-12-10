"""Captura as saídas do núcleo portátil, sem editar o JSON à mão.

Uso, a partir da raiz: python -m tests.gerar_triagem_nucleo_casos [--conferir]
Regenerar apenas ao aprovar uma nova versão do núcleo compartilhado.
"""

import argparse
import hashlib
import json
import unicodedata
from dataclasses import asdict
from pathlib import Path

from app.contagem import triagem_nucleo as nucleo


DESTINO = Path(__file__).parent / "fixtures" / "triagem_nucleo_casos.json"

# Entradas sintéticas fixas, copiadas da versão 1. Nunca lidas do JSON gerado.
NORMALIZAR = (
    None,
    '',
    '  \t\n',
    '  Perdigão-C/20kg ',
    'Nº 1',
    '½ KG',
    'carré suíno',
    'carre\u0301 sui\u0301no',
    'A_B/C—D',
    'ação, pingüim',
    'Straße',
)

TOKENS = (
    '',
    '  \t\n',
    'PIF PAF',
    '  PIF\tPAF\nSADIA ',
    'carré-C/20kg',
    'Nº 1 ½ KG',
)

CONTEM_SEQUENCIA = (
    ('SALSICHA PIF PAF 3KG', 'PIF PAF'),
    ('PIF PAF', 'PIF PAF'),
    ('PIF PAF SALSICHA', 'PIF PAF'),
    ('SALSICHA PIF PAF', 'PIF PAF'),
    ('PIF OUTRO PAF', 'PIF PAF'),
    ('PIFPAF', 'PIF PAF'),
    ('PIF PAF', 'PIF'),
    ('PIF PAF', 'PIF PAF SALSICHA'),
    ('', 'PIF'),
    ('PIF', ''),
    ('', ''),
    ('PIF PAF', ' \t'),
    ('pif paf', 'PIF PAF'),
    ('PIF\tPAF\n', 'PIF PAF'),
)

NOMES = (
    '',
    '  ',
    '12 X 500 G',
    '5,5 KG',
    'C/20',
    'C/ OSSO',
    'Nº 1',
    '½ KG',
    'CARRE SUI CONG SADIA IWP',
    'Carré Suíno a Vácuo Sadia 18kg',
    'Linguiça Toscana (sem marca)',
    'Congelado',
    'CONG IWP 20KG',
    'Carré Suíno (Congelado) Sadia',
    'Frango, congelado, Sadia',
    'Carré Suíno Congelado-Sadia',
    'Linguiça Calabresa Perdigão CX C/20 KG',
    'Carré Suíno Defumado Sadia',
    'CARRE SUINO TEMPERADO CONG SADIA',
    'Peito de Frango Sem Pele Sadia',
    'Peito de Frango c/ osso Cong',
    'Peito de Frango s/ pele',
    'ARROZ INT TIO JOAO',
    'FRANGO INTEIRO CONG SADIA',
    'CARRE SUINO FATIADO SADIA',
    'CARNE MOIDA DESOSSADA EM CUBOS',
    'CORTE NOBRE',
    'PECA NOBRE FRANGO',
    'carré suíno 5kg',
    '  Linguiça, à vácuo — Perdigão; [500 G]...  ',
    'FRANGO 10 CX SADIA',
    'PICANHA 1.5KG',
    'FRANGO C/20',
    'FRANGO CONG_IWP',
    'Frango,CONG,Sadia',
)

ALIASES_TEXTO = (
    ['Sadia', ['SADIA']],
    ['Pif Paf', ['PIF PAF', 'PIFPAF']],
    ['Perdigão', ['PERDIGAO']],
    ['Marca Teste', ['MARCA TESTE', 'MARCATESTE', '']],
)

MARCAS_TEXTO = (
    None,
    '',
    'Sadia',
    '  sadia ',
    'Pif Paf',
    'perdigão',
    'Marca Teste',
    'Outra Marca',
    '---',
)

NOMES_CHAVE = (
    ('CARRE SUI CONG SADIA IWP', [['SADIA']]),
    ('CARRE SUIN SADIA', [['SADIA']]),
    ('CARRE SUINA SADIA', [['SADIA']]),
    ('CARNE SUINA SADIA', [['SADIA']]),
    ('CARRE SUINO FATIADO SADIA', [['SADIA']]),
    ('CARRE SUINO DEFUMADO SADIA', [['SADIA']]),
    ('CARRE SUINO TEMPERADO SADIA', [['SADIA']]),
    ('Peito de Frango Sem Pele Sadia', [['SADIA']]),
    ('Peito de Frango c/ osso Sadia', [['SADIA']]),
    ('ARROZ INT TIO JOAO', []),
    ('Linguiça Toscana (sem marca)', [['SEM', 'MARCA']]),
    ('SALSICHA PIF PAF PIFPAF', [['PIF', 'PAF'], ['PIFPAF']]),
    ('CORTE NOBRE', [['NOBRE']]),
    ('LINGUICA NOBRE', [['NOBRE']]),
    ('LINHA NOBRE', [['NOBRE']]),
    ('PECA NOBRE FRANGO', [['NOBRE']]),
    ('Presunto Corte Nobre Nobre', [['NOBRE']]),
    ('SADIA', [['SADIA']]),
    ('CONG IWP 20KG', []),
    ('', []),
    ('Nº 1', []),
    ('½ KG', []),
    ('FRANGO SADIAS', [['SADIA']]),
    ('PRODUTO MARCA TESTE', [['MARCA', 'TESTE']]),
    ('NOBRE FRANGO CORTE', [['NOBRE']]),
    ('LINGUICA BANDEJA OURO', [['BANDEJA', 'OURO']]),
)

ANTES_DE_PALAVRA_COMUM = ['CARNE', 'CARNES', 'CORTE', 'CORTES', 'LINHA', 'PECA', 'PECAS']
CHAVES_SEM_PARAMETRO_DUVIDA = (
    {'antes_de_palavra_comum': ['CARNE', 'CARNES', 'CORTE', 'CORTES', 'LINHA', 'PECA', 'PECAS'], 'nome': 'CORTE NOBRE LINHA TESTE', 'palavras_comuns': [], 'sequencias_marca': [['NOBRE'], ['TESTE']]},
    {'antes_de_palavra_comum': [], 'nome': 'CORTE NOBRE LINHA TESTE', 'palavras_comuns': ['NOBRE'], 'sequencias_marca': [['NOBRE'], ['TESTE']]},
    {'antes_de_palavra_comum': ['LINHA'], 'nome': 'CORTE NOBRE LINHA TESTE', 'palavras_comuns': ['TESTE'], 'sequencias_marca': [['NOBRE'], ['TESTE']]},
)


ALIASES_TRIAGEM = (
    ("Sadia", ("SADIA",)), ("Seara", ("SEARA",)), ("Perdigão", ("PERDIGAO",)),
    ("Pif Paf", ("PIF PAF", "PIFPAF")), ("Nobre", ("NOBRE",)),
    ("Céu Azul", ("CEU AZUL",)),
)
CANONICOS_TRIAGEM = (
    (1, "Carré Suíno Sadia", "Sadia", ("0203",), 3),
    (2, "Carré Suíno Seara", "Seara", ("0203",), 3),
    (3, "Linguiça Defumada Sadia", "Sadia", ("1601",), 2),
    (4, "Coxa de Frango Sadia", "Sadia", ("0207",), 1),
    (5, "Bisteca Suína Sadia", "Sadia", ("0203",), 1),
    (6, "Carré Suíno", None, ("0203",), 1),
    (7, "Lombo Suíno Sadia", "Sadia", ("0203",), 0),
    (8, "Pernil Suíno Sadia", "Sadia", ("0203",), 1),
    (9, "Pernil Sadia", "Sadia", ("0203",), 1),
    (10, "Filé de Peito Sadia", "Sadia", ("0207",), 1),
    (11, "Picanha Bovina Sadia", "Sadia", ("0201",), 1),
    (12, "Picanha Sadia", "Sadia", ("0201",), 1),
)
HISTORICO_TRIAGEM = (
    ("CARRE SUI CONG SADIA IWP", "Sadia", "02031900", 1, 3),
    ("CARRE SUI CONG IWP", "Seara", "02031900", 2, 1),
    ("CARRE SUI CONG SEARA", "Seara", "02031900", 2, 1),
    ("LINGUICA DEFUMADA SADIA", "Sadia", "16010000", 3, 2),
    ("COXA FRANGO SADIA", "Sadia", "02071400", 4, 1),
    ("BISTECA SUINA SADIA", "Sadia", "02031900", 5, 1),
    ("CARRE SUINO", None, "02031900", 6, 1),
    ("PERNIL SUINO SADIA", "Sadia", "02032900", 8, 1),
    ("PERNIL SUINO SADIA", "Sadia", "02032900", 9, 1),
    ("PALETA SUINA SADIA", "Sadia", "02032900", 99, 2),
    ("COSTELA SUINA SADIA", "Sadia", "02032900", 2, 1),
    ("FILE PEITO SADIA", "Sadia", "02071400", 10, 1),
    ("PICANHA SADIA", "Sadia", "02013000", 11, 1),
    ("PICANHA FATIADA SADIA", "Sadia", "02013000", 12, 1),
)
# Nome, descrição, marca, NCM, classe, canônico, trava, itens: tabela do contrato.
CASOS_TRIAGEM = (
    ("sim_exato", "CARRE SUI CONG SADIA IWP", "Sadia", "02031900", "SIM", 1, None, 3),
    ("marca_diferente", "CARRE SUI CONG IWP", "Sadia", "02031900", "TALVEZ_SIM", 1, None, 0),
    ("com_marca_x_sem_marca", "CARRE SUI CONG IWP", None, "02031900", "TALVEZ_SIM", 6, None, 0),
    ("ncm_diferente", "CARRE SUI CONG SADIA IWP", "Sadia", "02032100", "TALVEZ_SIM", 1, None, 0),
    ("ncm_ausente", "CARRE SUI CONG SADIA IWP", "Sadia", None, "TALVEZ_NAO", None, 1, 0),
    ("ncm_zeros", "CARRE SUI CONG SADIA IWP", "Sadia", "00000000", "TALVEZ_NAO", None, 1, 0),
    ("ncm_nao_ascii", "CARRE SUI CONG SADIA IWP", "Sadia", "\u0660\u0662\u0660\u0663\u0661\u0669\u0660\u0660", "TALVEZ_NAO", None, 1, 0),
    ("so_marca", "SADIA", "Sadia", "02031900", "TALVEZ_NAO", None, 2, 0),
    ("carne_suina", "CARNE SUINA SADIA", "Sadia", "02031900", "TALVEZ_NAO", None, 2, 0),
    ("historico_dividido", "PERNIL SUINO SADIA", "Sadia", "02032900", "TALVEZ_NAO", None, 4, 2),
    ("canonico_apagado", "PALETA SUINA SADIA", "Sadia", "02032900", "TALVEZ_NAO", 99, 5, 2),
    ("canonico_outra_marca", "COSTELA SUINA SADIA", "Sadia", "02032900", "TALVEZ_NAO", 2, 5, 1),
    ("canonico_recusado", "FILE PEITO SADIA", "Sadia", "02071400", "TALVEZ_NAO", 10, 6, 1),
    ("sim_linguica_defumada", "LINGUICA DEFUMADA SADIA", "Sadia", "16010000", "SIM", 3, None, 2),
    ("talvez_sim_tamanho", "CARRE SUINO SADIA 18KG", "Sadia", "02031900", "TALVEZ_SIM", 1, None, 0),
    ("talvez_sim_conservacao", "CARRE SUINO RESFRIADO SADIA", "Sadia", "02031900", "TALVEZ_SIM", 1, None, 0),
    ("coxa_x_sobrecoxa", "SOBRECOXA FRANGO SADIA", "Sadia", "02071400", "TALVEZ_NAO", None, None, 0),
    ("carre_x_lombo", "LOMBO SUINO SADIA", "Sadia", "02031900", "NAO", None, None, 0),
    ("coxa_x_coxao", "COXAO MOLE SADIA", "Sadia", "02013000", "NAO", None, None, 0),
    ("carre_x_temperado", "CARRE SUINO TEMPERADO SADIA", "Sadia", "02031900", "TALVEZ_NAO", None, None, 0),
    ("divergentes_no_historico", "PERNIL SUINO SADIA 10KG", "Sadia", "02032900", "TALVEZ_NAO", None, None, 0),
    ("divergentes_historico_x_nome", "PICANHA SADIA 1KG", "Sadia", "02013000", "TALVEZ_NAO", None, None, 0),
    ("candidato_outro_ncm", "CARRE SUINO SADIA 18KG", "Sadia", "16010000", "TALVEZ_NAO", 1, None, 0),
    ("candidato_recusado", "FILE PEITO SADIA 1KG", "Sadia", "02071400", "TALVEZ_NAO", 10, None, 0),
    ("marca_fora_da_lista", "PICANHA BOVINA FRIBOI", "Friboi", "02013000", "NAO", None, None, 0),
    ("marcas_em_conflito", "SADIA SEARA", None, "02031900", "TALVEZ_NAO", None, 2, 0),
    ("codigos_sem_letras", "12X500 C10 TP1", None, "02031900", "TALVEZ_NAO", None, 2, 0),
    ("carre_x_bisteca", "BISTECA SUINA SADIA 1KG", "Sadia", "02031900", "TALVEZ_SIM", 5, None, 0),
    ("sim_marca_propria", "CARRE SUI CONG SEARA", "Seara", "02031900", "SIM", 2, None, 1),
    ("sim_um_item", "COXA FRANGO SADIA", "Sadia", "02071400", "SIM", 4, None, 1),
    ("talvez_sim_so_historico", "COXA FRANGO SADIA 1KG", "Sadia", "02071400", "TALVEZ_SIM", 4, None, 0),
)
CHAVES_IDENTIDADE = (
    "CARRE SUINO", "CARNE SUINO", "SADIA SEARA", "12X500 C10 TP1", "PIF PAF SALSICHA",
    "", "LINGUICA DE FRANGO", "CEU AZUL QUEIJO", "COXA COXA", "ABC", "AB",
)
SEQUENCIAS_INVALIDAS = ([[]], ["SADIA"], [["SADIA", 1]], [["sadia"]], [["PIF PAF"]], [[""]])


def _casos_triagem() -> dict:
    listas = (ALIASES_TRIAGEM, frozenset({"NOBRE"}), frozenset(ANTES_DE_PALAVRA_COMUM))
    historico = sorted(
        (
            nucleo.GrupoHistorico(
                nucleo.normalizar(d), nucleo.chave_de_triagem(d, m, *listas),
                nucleo.normalizar(m or ""), n, x, quantidade,
            )
            for d, m, n, x, quantidade in HISTORICO_TRIAGEM
        ),
        key=lambda g: (g.descricao_norm, g.chave, g.marca_norm, g.ncm, g.canonico_id),
    )
    canonicos = tuple(
        nucleo.CanonicoTriagem(id, nome, marca, frozenset(ncm4), itens)
        for id, nome, marca, ncm4, itens in CANONICOS_TRIAGEM
    )
    contexto = nucleo.ContextoTriagem(
        tuple(historico), canonicos,
        frozenset({("FILE PEITO SADIA", "SADIA", 10), ("FILE PEITO SADIA 1KG", "SADIA", 10)}),
        *listas,
    )
    casos = []
    for numero, linha in enumerate(CASOS_TRIAGEM, start=1):
        nome, descricao, marca, ncm, classe, canonico_id, trava, itens = linha
        item = nucleo.ItemTriagem(100 + numero, descricao, marca, ncm)
        resultado = nucleo.triar(item, contexto)
        obtido = (resultado.classe, resultado.canonico_id, resultado.trava, resultado.itens_historico)
        esperado = (classe, canonico_id, trava, itens)
        if obtido != esperado:
            raise ValueError(f"Caso {numero} ({nome}): {obtido!r} != {esperado!r}")
        casos.append({
            "nome": nome, "contexto": "padrao", "item": asdict(item),
            "esperado": {**asdict(resultado), "confianca":
                         str(resultado.confianca) if resultado.confianca is not None else None},
        })
    return {
        "contextos": {"padrao": {
            "aliases_por_marca": [[nome, list(aliases)] for nome, aliases in ALIASES_TRIAGEM],
            "palavras_comuns": sorted(contexto.palavras_comuns),
            "antes_de_palavra_comum": sorted(contexto.antes_de_palavra_comum),
            "canonicos": [{**asdict(c), "ncm4": sorted(c.ncm4)} for c in canonicos],
            "historico": [asdict(g) for g in historico],
            "recusas": [list(r) for r in sorted(contexto.recusas)],
        }},
        "casos": casos,
    }


def _casos_chave_invalida() -> list[dict]:
    casos = []
    for sequencias in SEQUENCIAS_INVALIDAS:
        entrada = {
            "nome": "", "sequencias_marca": sequencias,
            "palavras_comuns": [], "antes_de_palavra_comum": [],
        }
        try:
            nucleo.chave(**entrada)
        except (ValueError, TypeError) as exc:
            casos.append({"entrada": entrada, "erro": type(exc).__name__})
        else:
            raise ValueError(f"Sequência inválida aceita: {sequencias!r}")
    return casos


def gerar_casos() -> dict:
    entradas_chave = [
        {
            "nome": nome, "sequencias_marca": sequencias,
            "palavras_comuns": ["NOBRE"],
            "antes_de_palavra_comum": ANTES_DE_PALAVRA_COMUM,
            "sem_duvida": sem_duvida,
        }
        for nome, sequencias in NOMES_CHAVE
        for sem_duvida in (False, True)
    ] + list(CHAVES_SEM_PARAMETRO_DUVIDA)
    casos = {
        "versao_nucleo": nucleo.VERSAO_NUCLEO,
        "sha256_nucleo": hashlib.sha256(
            Path(nucleo.__file__).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest(),
        "constantes": {
            nome: sorted(getattr(nucleo, nome))
            for nome in (
                "VAZIAS", "GENERICAS", "TERMOS_CONSERVACAO",
                "TERMOS_EMBALAGEM", "TERMOS_EM_DUVIDA",
            )
        },
        "abreviacoes": dict(nucleo.ABREVIACOES),
        "normalizar": [
            {"entrada": entrada, "esperado": nucleo.normalizar(entrada)}
            for entrada in NORMALIZAR
        ],
        "tokens": [
            {"entrada": entrada, "esperado": nucleo.tokens(entrada)} for entrada in TOKENS
        ],
        "contem_sequencia": [
            {"descricao": descricao, "trecho": trecho,
             "esperado": nucleo.contem_sequencia(descricao, trecho)}
            for descricao, trecho in CONTEM_SEQUENCIA
        ],
        "nomes": [
            {"nome": nome, "limpar_nome_embalagem": nucleo.limpar_nome_embalagem(nome),
             "limpar_nome": nucleo.limpar_nome(nome),
             "termos_em_duvida": sorted(nucleo.termos_em_duvida(nome))}
            for nome in NOMES
        ],
        "sequencias_da_marca": [
            {"marca": marca, "aliases_por_marca": list(ALIASES_TEXTO),
             "esperado": [list(s) for s in nucleo.sequencias_da_marca(marca, ALIASES_TEXTO)]}
            for marca in MARCAS_TEXTO
        ],
        "chave": [
            {"entrada": entrada, "esperado": nucleo.chave(
                **{**entrada, "sequencias_marca": [tuple(s) for s in entrada["sequencias_marca"]]}
            )}
            for entrada in entradas_chave
        ],
    }
    casos.update({
        "chave_invalida": _casos_chave_invalida(),
        "constantes_triagem": {
            "classes": list(nucleo.CLASSES), "confianca_sim": str(nucleo.CONFIANCA_SIM),
            "tamanho_max_motivo": nucleo.TAMANHO_MAX_MOTIVO,
        },
        "palavras_de_identidade": {
            "aliases_por_marca": [[nome, list(aliases)] for nome, aliases in ALIASES_TRIAGEM],
            "casos": [{"chave": k, "esperado": nucleo.palavras_de_identidade(k, ALIASES_TRIAGEM)}
                      for k in CHAVES_IDENTIDADE],
        },
        "triar": _casos_triagem(),
    })
    return casos


def serializar(casos: dict) -> str:
    texto = json.dumps(casos, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return "".join(
        f"\\u{ord(c):04x}" if unicodedata.combining(c) else c for c in texto
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conferir", action="store_true")
    args = parser.parse_args()
    gerado = serializar(gerar_casos()).encode("utf-8")
    if args.conferir:
        igual = gerado == DESTINO.read_bytes().replace(b"\r\n", b"\n")
        print("JSON confere com o núcleo." if igual else "JSON difere do núcleo; regenere os casos.")
        return 0 if igual else 1
    DESTINO.write_bytes(gerado)
    print(f"JSON gerado: {DESTINO.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
