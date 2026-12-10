import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize("chave", ["", "change-me", "CHANGE-ME", "curta-demais", "troque_por_uma_chave_secreta_longa"])
def test_secret_key_fraca_impede_a_subida(chave):
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(secret_key=chave, _env_file=None)


def test_secret_key_forte_e_aceita():
    chave = "x" * 48
    assert Settings(secret_key=chave, _env_file=None).secret_key == chave


@pytest.mark.parametrize("limiar", [0, -0.1, 1.01])
def test_limiar_do_filtro_por_nome_fora_da_faixa_impede_a_subida(limiar):
    with pytest.raises(ValidationError, match="NORMALIZACAO_FILTRO_LIMIAR"):
        Settings(secret_key="x" * 48, normalizacao_filtro_limiar=limiar, _env_file=None)


def test_limiar_do_filtro_por_nome_padrao():
    assert Settings(secret_key="x" * 48, _env_file=None).normalizacao_filtro_limiar == 0.65
