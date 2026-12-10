"""Captura as saídas atuais, sem editar o JSON à mão.

Uso, a partir da raiz: python -m tests.gerar_golden_nome_canonico
Regenerar apenas ao aprovar uma nova referência de comportamento.
"""

import json
import unicodedata
from itertools import product
from pathlib import Path

from app.contagem.marca import normalizar_texto
from app.contagem.nome_canonico import (
    agrupar_canonicos,
    chave_nome_canonico,
    chave_sem_duvida,
    limpar_nome_canonico,
    limpar_nome_embalagem,
    termos_em_duvida,
)


DESTINO = Path(__file__).parent / "fixtures" / "nome_canonico_golden.json"
MARCAS = (None, "Sadia", "Nobre", "Pif Paf", "Perdigão", "Marca Teste", "Céu Azul", "Aurora")

# Corpus fixo e sintético: não depende da coleta nem da execução dos testes.
CORPUS = (
    # Casos de tests/test_nome_canonico.py (inclusive saídas limpas).
    "CARRE SUINO SADIA",
    "CARRE SUINO CONGELADO SADIA",
    "CARRE SUI CONG SADIA IWP",
    "Carré Suíno Congelado Sadia",
    "Carré Suíno Resfriado (Sadia)",
    "CARRE SUI CONG IWP PVAR SADIA CX 18KG",
    "Carré Suíno a Vácuo Sadia",
    "Carré Suíno Sadia Bandeja",
    "Carré Suíno In Natura",
    "CARRE SUINO DEFUMADO SADIA",
    "BISTECA SUINA SADIA",
    "LOMBO SUINO CONGELADO SADIA",
    "CARRE SUINO TEMPERADO CONG SADIA",
    "CARRE SUINO FATIADO SADIA",
    "CARRE SUINO",
    "Linguiça Toscana (sem marca)",
    "Linguiça Toscana",
    "ARROZ INT TIO JOAO",
    "ARROZ TIO JOAO",
    "FRANGO INTEIRO CONG SADIA",
    "FRANGO SADIA",
    "Peito de Frango Sem Pele Sadia",
    "Carré Suíno Sadia",
    "CARRE SUI SADIA",
    "Carré Suíno a Vácuo Sadia 18kg",
    "Linguiça Calabresa - Congelada - Perdigão",
    "Linguiça Calabresa - Perdigão",
    "Carré Suíno Defumado Sadia",
    "Carré Suíno Fatiado Sadia",
    "Arroz Int Tio João",
    "Congelado",
    "Carré Suíno (Congelado) Sadia",
    "Frango, congelado, Sadia",
    "Frango, Sadia",
    "Carré Suíno Cong. Sadia IWP",
    "Carré Suíno Congelado-Sadia",
    "Peito de Frango c/ osso Cong",
    "Peito de Frango c/ osso",
    "Linguiça Calabresa Perdigão CX C/20 KG",
    "Linguiça Calabresa Perdigão",
    "Peito de Frango s/ pele",
    "Presunto Corte Nobre Nobre",
    "Presunto Corte",
    "Presunto Nobre",
    "Presunto",
    "PRODUTO X CONGELADO CX 5KG",
    "PRODUTO X SADIA",
    "PRODUTO X RESFRIADO IWP",
    "PRODUTO X",
    "PRODUTO Y",
    "PRODUTO Y CX",
    "",
    "PRODUTO X CX",
    "PRODUTO X 5KG",
    # Descrições de tests/test_contagem_marca.py.
    "  Perdigão-C/20kg ",
    "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO",
    "CARRE SUINO SADIA CX C/20 KG",
    "LINGUICA PERDIGÃO 5KG",
    "LINGUICA PERDIGAO 5KG",
    "SALSICHA PIF PAF 3KG",
    "QUEIJO CEU AZUL FATIADO",
    "PRESUNTO BELLO 1KG",
    "PRESUNTO CAMBELLO 1KG",
    "FRANGO SADIAS 1KG",
    "LING CALAB PD 5KG",
    "LING SD 5KG",
    "COMBO SADIA E SEARA",
    "LINGUI A FRANGO CG CHURRASCO",
    "CORTE NOBRE BOVINO",
    "CARNES NOBRES NOBRE PECA",
    "PECA NOBRE SUINA",
    "MORTADELA NOBRE",
    "NOBRE MORTADELA 3KG",
    "LINHA NOBRE FRIOS",
    "LINGUICA AURORA 5KG",
    "LING PERDIGAO",
    "LINGUICA DE FRANGO AURORA 5KG",
    "FRG IND LINGUICA 5 KG",
    "LINGUICA TIPO CALABRESA CX.15KG",
    "LING CALAB SD 5KG",
    "LINGUICA AURORA",
    "LINGUICA SEARA",
    "LINGUICA 5KG",
    "LINGUICA SEM MARCA",
    "MIX SADIA SEARA",
    "LING AURORA",
    "FRG 5KG",
    "LINGUICA AURORA 1KG",
    "LINGUICA AURORA 2KG",
    "CARRE SADIA",
    "CARRE SADIA CX",
    "CARRE SUI CONG IWP PVAR SD",
    "CORTE NOBRE",
    "CARNES NOBRES",
    "CARRE SUI CONG",
    # Limpeza de embalagem já coberta em test_propor_fusao_canonicos.py.
    "Linguiça Calabresa Perdigão 10kg",
    "Linguiça Tipo Calabresa Nutribras CX.15KG",
    "Linguiça Tipo Calabresa Nutribras",
    "Carré Suíno Sadia CX 4PCT 18KG",
    "Linguiça de Carne Suína - Aurora - 5 KG - Churrasco",
    "Linguiça de Carne Suína - Aurora - Churrasco",
    "Cerveja Stella 350ml",
    "Cerveja Stella",
    "Leite Italac 12 x 1L",
    "Leite Italac",
    "Arroz Tio João 5,5kg",
    "Arroz Tio João",
    "Presunto Sadia PCT 500 G",
    "Presunto Sadia",
    "Queijo Frico 2 UN",
    "Queijo Frico",
    "Peito de Frango Sadia",
    "5KG",
    # Casos adicionais do contrato R3a-1.
    "12 X 500 G",
    "5,5 KG",
    "C/20",
    "C/ OSSO",
    "LINGUICA NOBRE",
    "PIF PAF",
    "Nº 1",
    "½ KG",
    "SADIA",
    "CONG IWP 20KG",
    "CARNE SUINA SADIA",
    "PIFPAF",
    "LINHA NOBRE",
    "PECA NOBRE FRANGO",
    "carré suíno 5kg",
    "Marca Teste",
    "Carré Suíno (Marca Teste) 5kg",
    "  Linguiça, à vácuo — Perdigão; [500 G]...  ",
    # Termos literais: não derivar das definições que o golden protege.
    "FRANGO CNG SADIA",
    "FRANGO RESF SADIA",
    "CARNE RESFRIADA SADIA",
    "FRANGO RESFRIADO SADIA",
    "FRANGOS RESFRIADOS SADIA",
    "CARNES RESFRIADAS SADIA",
    "FRANGO REFRIGERADO SADIA",
    "CARNE REFRIGERADA SADIA",
    "FRANGOS REFRIGERADOS SADIA",
    "CARNES REFRIGERADAS SADIA",
    "FRANGOS CONGELADOS SADIA",
    "CARNES CONGELADAS SADIA",
    "FRANGO CAIXA SADIA",
    "FRANGO PACOTE SADIA",
    "FRANGO EMBALADO SADIA",
    "CARNE EMBALADA SADIA",
    "FRANGO GRANEL SADIA",
    "FRANGO A GRANEL SADIA",
    "FRANGO BDJ SADIA",
    "FRANGO BANDEJAS SADIA",
    "CARNE INTEIRA SADIA",
    "CARNES INTEIRAS SADIA",
    "FRANGOS INTEIROS SADIA",
    "FRANGO VACUO SADIA",
    "FRANGO COM OSSO SADIA",
    "FRANGO SEM OSSO SADIA",
    "FRANGO S/ OSSO SADIA",
    "FRANGO C/ PELE SADIA",
    "FRANGO COM PELE SADIA",
    "CARNE FATIADA SADIA",
    "CARNES FATIADAS SADIA",
    "FRANGOS FATIADOS SADIA",
    "FRANGO MOIDO SADIA",
    "CARNE MOIDA SADIA",
    "FRANGO PICADO SADIA",
    "CARNE PICADA SADIA",
    "FRANGO CUBOS SADIA",
    "FRANGO TIRAS SADIA",
    "FRANGO PEDACOS SADIA",
    "FRANGO DESOSSADO SADIA",
    "CARNE DESOSSADA SADIA",
    "CARRE SUIN SADIA",
    # Flexões de unidades com número e tokens soltos têm regex distintas.
    "PEITO FRANGO 500 GR",
    "PEITO FRANGO 500 GRS",
    "OLEO 2 LT",
    "OLEO 2 LTS",
    "SALSICHA 10 UND",
    "SALSICHA 10 UNDS",
    "SALSICHA 10 UNID",
    "SALSICHA 10 UNIDS",
    "SALSICHA 10 PC",
    "SALSICHA 10 PCS",
    "SALSICHA 2 CXA",
    "PEITO FRANGO 5 KGS",
    "OLEO 500 MLS",
    "SALSICHA 10 PCTS",
    "FRANGO CXA SADIA",
    "FRANGO CX SADIA",
    "FRANGO PCT SADIA",
    "FRANGO PC SADIA",
    "FRANGO UNID SADIA",
    "FRANGO UND SADIA",
    "FRANGO UN SADIA",
    "FRANGO KG SADIA",
    "FRANGO GR SADIA",
    "FRANGO G SADIA",
    "OLEO ML",
    "OLEO LT",
    "OLEO L",
    "CARNE NOBRE",
    "CARNES NOBRE",
    "CORTES NOBRE",
    "PECAS NOBRE",
    "FRANGO SADIA/",
    "FRANGO SADIA,",
    "FRANGO SADIA.",
    "–FRANGO SADIA–",
    "—FRANGO SADIA—",
    # Entrada decomposta a partir de um literal, independente da implementação.
    unicodedata.normalize("NFD", "carré suíno"),
)


def gerar_golden() -> dict:
    nomes = [
        {
            "nome": nome,
            "normalizar_texto": normalizar_texto(nome),
            "limpar_nome_embalagem": limpar_nome_embalagem(nome),
            "limpar_nome_canonico": limpar_nome_canonico(nome),
            "termos_em_duvida": sorted(termos_em_duvida(nome)),
        }
        for nome in CORPUS
    ]
    chaves = [
        {
            "nome": nome,
            "marca": marca,
            "chave_nome_canonico": list(chave_nome_canonico(nome, marca)),
            "chave_sem_duvida": list(chave_sem_duvida(nome, marca)),
        }
        for nome, marca in product(CORPUS, MARCAS)
    ]
    canonicos = [
        {"id": i, "nome_canonico": caso["nome"], "marca": caso["marca"]}
        for i, caso in enumerate(chaves, start=1)
    ]
    canonicos_sem_marca = [
        {"id": 9, "nome_canonico": "CARRE SUINO SADIA"},
        {"id": 3, "nome_canonico": "CARRE SUINO SADIA", "marca": "Sadia"},
        {"id": 7, "nome_canonico": "PRODUTO Y", "marca": None},
        {"id": 2, "nome_canonico": "PRODUTO Y CX"},
    ]
    nome_marca_vazia = "Linguiça Toscana (sem marca)"
    return {
        "nomes": nomes,
        "chaves": chaves,
        "agrupar_canonicos": [list(grupo) for grupo in agrupar_canonicos(canonicos)],
        "bordas": {
            "normalizar_texto_none": normalizar_texto(None),
            "chave_marca_vazia": {
                "nome": nome_marca_vazia,
                "marca": "",
                "chave_nome_canonico": list(chave_nome_canonico(nome_marca_vazia, "")),
                "chave_sem_duvida": list(chave_sem_duvida(nome_marca_vazia, "")),
            },
            "canonicos_sem_marca": canonicos_sem_marca,
            "agrupar_canonicos_sem_marca": [list(grupo) for grupo in agrupar_canonicos(canonicos_sem_marca)],
        },
    }


def main():
    texto = json.dumps(gerar_golden(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    DESTINO.write_bytes(texto.encode("utf-8"))
    print(f"Golden gerado em: {DESTINO}")


if __name__ == "__main__":
    main()
