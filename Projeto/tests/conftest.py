import os
from unittest.mock import MagicMock

# Antes de qualquer `import app...`: app/core/config.py recusa subir sem uma
# SECRET_KEY forte, e o CI não tem .env.
os.environ.setdefault("SECRET_KEY", "chave-de-teste-apenas-para-pytest-0123456789abcdef")
# O compose de dev liga as docs da API no container `api`; os testes cobrem o
# default de produção (desligado), então forçam o valor antes de importar o app.
os.environ["EXPOR_DOCS_API"] = "false"
# Mesmo motivo: o .env de quem desenvolve liga o agente de normalização.
os.environ["AGENTE_MODO"] = "desligado"
os.environ["AGENTE_DISPARO"] = "manual"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models import models  # noqa: F401 -- registra as tabelas em Base.metadata


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _sem_broker_de_verdade(monkeypatch):
    """
    routes_auth._processar_decisao chama enviar_notificacao_resultado_cadastro
    .delay(...) de verdade -- em CI não existe Redis (só roda `pytest -v`,
    sem serviço de broker), então isso derrubava os testes do endpoint de
    aprovação com "Error -3 connecting to redis". Autouse porque qualquer
    teste que bata nesse endpoint precisa disso, e não custa nada nos que não
    batem.
    """
    monkeypatch.setattr(
        "app.api.routes_auth.enviar_notificacao_resultado_cadastro", MagicMock()
    )
    # _atualizar_status_arquivo_lote dispara aplicar_eventos_pendentes.delay(...)
    # assim que o último ArquivoLote de um lote termina -- qualquer teste que
    # processe um lote até o fim bateria nisso, mesmo sem tocar em eventos.
    monkeypatch.setattr("app.workers.tasks.aplicar_eventos_pendentes.delay", MagicMock())
    # Confirmar/rejeitar sugestão, PATCH /itens e fim de lote enfileiram o
    # recálculo da contagem (testes do recálculo chamam o motor/a task direto).
    monkeypatch.setattr("app.workers.tasks.recalcular_contagem_caso.delay", MagicMock())
    monkeypatch.setattr("app.workers.tasks.executar_reprocessamento.delay", MagicMock())
    monkeypatch.setattr("app.workers.tasks.executar_reprocessamento.apply_async", MagicMock())


@pytest.fixture(autouse=True)
def _sem_embedding_de_verdade(monkeypatch):
    """
    Mesmo racional do fixture de broker acima, mas para a API de embedding
    do Gemini: app.workers.tasks (ao criar um ProdutoCanonico sugerido pela
    IA) e app.api.routes_produtos::criar_canonico chamam gerar_embeddings de
    verdade -- sem API key/rede em CI, isso quebraria qualquer teste que
    crie um produto canônico. Devolve um vetor fixo (não-nulo) por texto de
    entrada; testes que precisam controlar o vetor/a similaridade sobrescrevem
    este mock localmente.
    """
    mock_embeddings = MagicMock(
        side_effect=lambda textos, *args, **kwargs: [[0.1, 0.2, 0.3] for _ in textos]
    )
    monkeypatch.setattr("app.workers.tasks.gerar_embeddings", mock_embeddings)
    monkeypatch.setattr("app.api.routes_produtos.gerar_embeddings", mock_embeddings)
    monkeypatch.setattr(
        "app.api.routes_consulta.gerar_embedding_pergunta", lambda texto: [0.1, 0.2, 0.3]
    )
    monkeypatch.setattr("app.scripts.backfill_embeddings.gerar_embeddings", mock_embeddings)


class TravaNormalizacaoFalsa:
    """Substitui o Redis de app/core/trava_normalizacao.py por um dict, com
    a mesma semântica (adquirir só se livre; renovar/liberar só pelo dono)."""

    def __init__(self):
        self.donos: dict[int, str] = {}

    def adquirir(self, cliente_caso_id, task_id):
        if cliente_caso_id in self.donos:
            return False
        self.donos[cliente_caso_id] = task_id
        return True

    def task_em_andamento(self, cliente_caso_id):
        return self.donos.get(cliente_caso_id)

    def renovar(self, cliente_caso_id, task_id):
        return self.donos.get(cliente_caso_id) == task_id

    def liberar(self, cliente_caso_id, task_id):
        if self.donos.get(cliente_caso_id) == task_id:
            del self.donos[cliente_caso_id]


@pytest.fixture(autouse=True)
def trava_normalizacao(monkeypatch):
    """
    Mesmo racional de _sem_broker_de_verdade: em CI não existe Redis, e a
    rota de disparo e a task de normalização usam a trava por caso. Zera
    também as esperas entre tentativas de um lote, para os testes de retry
    não dormirem de verdade.
    """
    trava = TravaNormalizacaoFalsa()
    for nome in ("adquirir", "task_em_andamento", "renovar", "liberar"):
        monkeypatch.setattr(f"app.core.trava_normalizacao.{nome}", getattr(trava, nome))
    monkeypatch.setattr("app.workers.tasks.ESPERAS_ENTRE_TENTATIVAS", (0, 0))
    return trava


class JanelaAgenteFalsa:
    def __init__(self):
        self.marcas: dict[int, str] = {}
        self.sequencia = 0

    def registrar(self, cliente_caso_id):
        self.sequencia += 1
        marca = f"marca-{self.sequencia}"
        self.gravar(cliente_caso_id, marca)
        return marca

    def gravar(self, cliente_caso_id, marca):
        self.marcas[cliente_caso_id] = marca

    def marca_atual(self, cliente_caso_id):
        return self.marcas.get(cliente_caso_id)


@pytest.fixture(autouse=True)
def janela_agente(monkeypatch):
    """Substitui o Redis da janela de espera por um dicionário previsível."""
    fake = JanelaAgenteFalsa()
    monkeypatch.setattr("app.agente.janela.registrar", fake.registrar)
    monkeypatch.setattr("app.agente.janela.gravar", fake.gravar)
    monkeypatch.setattr("app.agente.janela.marca_atual", fake.marca_atual)
    return fake


class TravaContagemFalsa:
    """Substitui o Redis de app/core/trava_contagem.py por dict/set, com a
    mesma semântica (trava só pelo dono; marca "sujo" consumida uma vez)."""

    def __init__(self):
        self.donos: dict[int, str] = {}
        self.sujos: set[int] = set()
        self.falhas: dict[int, str] = {}

    def registrar_falha(self, cliente_caso_id, texto):
        self.falhas[cliente_caso_id] = texto

    def limpar_falha(self, cliente_caso_id):
        self.falhas.pop(cliente_caso_id, None)

    def ultima_falha(self, cliente_caso_id):
        if cliente_caso_id in self.falhas:
            return {"texto": self.falhas[cliente_caso_id], "em": "2026-01-01T00:00:00"}
        return None

    def adquirir(self, cliente_caso_id, task_id):
        if cliente_caso_id in self.donos:
            return False
        self.donos[cliente_caso_id] = task_id
        return True

    def renovar(self, cliente_caso_id, task_id):
        return self.donos.get(cliente_caso_id) == task_id

    def liberar(self, cliente_caso_id, task_id):
        if self.donos.get(cliente_caso_id) == task_id:
            del self.donos[cliente_caso_id]

    def marcar_sujo(self, cliente_caso_id):
        self.sujos.add(cliente_caso_id)

    def recalculo_pendente(self, cliente_caso_id):
        return cliente_caso_id in self.donos or cliente_caso_id in self.sujos

    def consumir_sujo(self, cliente_caso_id):
        if cliente_caso_id in self.sujos:
            self.sujos.discard(cliente_caso_id)
            return True
        return False


@pytest.fixture(autouse=True)
def trava_contagem(monkeypatch):
    """Mesmo racional de trava_normalizacao, para a trava do recálculo da
    contagem."""
    trava = TravaContagemFalsa()
    for nome in (
        "adquirir", "renovar", "liberar", "marcar_sujo", "consumir_sujo",
        "registrar_falha", "limpar_falha", "ultima_falha", "recalculo_pendente",
    ):
        monkeypatch.setattr(f"app.core.trava_contagem.{nome}", getattr(trava, nome))
    return trava


class TravaReprocessamentoFalsa:
    """Substitui o Redis de app/core/trava_reprocessamento.py por um dono
    único em memória (trava global, só o dono renova/libera)."""

    def __init__(self):
        self.dono: str | None = None

    def adquirir(self, task_id):
        if self.dono is not None:
            return False
        self.dono = task_id
        return True

    def renovar(self, task_id):
        return self.dono == task_id

    def liberar(self, task_id):
        if self.dono == task_id:
            self.dono = None

    def em_andamento(self):
        return self.dono is not None

    def livre_confirmada(self):
        return self.dono is None


@pytest.fixture(autouse=True)
def trava_reprocessamento(monkeypatch):
    """Mesmo racional de trava_contagem, para a trava global do reprocessamento."""
    trava = TravaReprocessamentoFalsa()
    for nome in ("adquirir", "renovar", "liberar", "em_andamento", "livre_confirmada"):
        monkeypatch.setattr(f"app.core.trava_reprocessamento.{nome}", getattr(trava, nome))
    return trava


class LimiteTaxaFalso:
    """Substitui o Redis de app/core/limite_taxa.py por um contador em dict
    (janela nunca expira dentro de um teste)."""

    def __init__(self):
        self.contagens: dict[str, int] = {}

    def incrementar(self, chave, janela_s):
        self.contagens[chave] = self.contagens.get(chave, 0) + 1
        return self.contagens[chave], janela_s


@pytest.fixture(autouse=True)
def limite_taxa(monkeypatch):
    """Mesmo racional de trava_normalizacao: em CI não existe Redis. Zerado
    a cada teste, então nenhum teste esbarra no limite de outro."""
    falso = LimiteTaxaFalso()
    monkeypatch.setattr("app.core.limite_taxa._incrementar", falso.incrementar)
    return falso


@pytest.fixture
def db_session_factory(monkeypatch):
    """
    Banco SQLite em memória, isolado por teste, usado no lugar do MySQL real.
    As rotas/tasks que fazem `SessionLocal()` direto (sem Depends) são
    repatchadas para essa fábrica -- é assim que o projeto acessa o banco
    fora do fluxo async do fastapi-users (ver app/core/database.py).
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    # expire_on_commit=False: os testes seguram referências a objetos ORM
    # depois de fechar a sessão que os criou (ex: pegar admin.id depois de
    # um commit posterior na mesma sessão) -- sem isso, o SQLAlchemy expira
    # os atributos no commit e tentar acessá-los de novo estoura
    # DetachedInstanceError.
    TestSessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
    )

    monkeypatch.setattr("app.api.routes_auth.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.workers.tasks.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_produtos.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_casos.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_upload.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_notas.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_dashboard.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_consulta.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_consulta.SessionConsulta", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_usuarios.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_auditoria.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_reprocessamentos.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.scripts.backfill_embeddings.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.scripts.reprocessar_campos_auditoria.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_contagem.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_quantidade.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.scripts.conferir_contagem.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.scripts.pacote_conferencia.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.agente.ganchos.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_agente_metricas.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.api.routes_agente.SessionLocal", TestSessionLocal)
    monkeypatch.setattr("app.scripts.medir_normalizacao.SessionLocal", TestSessionLocal)

    yield TestSessionLocal

    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(scope="session")
def client():
    from app.main import app

    return TestClient(app)


@pytest.fixture
def logar_usuario():
    """
    Sobrescreve a dependência usuario_atual_ativo (fastapi-users, que roda
    no engine async) para simular um usuário logado nas rotas de negócio,
    sem precisar gerar um JWT de verdade. `client` é scope="session", então
    não dá pra usar monkeypatch aqui -- o override é global no app e
    precisa ser limpo no teardown de cada teste pra não vazar pros outros.
    """
    from app.core.auth import usuario_atual_ativo
    from app.main import app

    def _logar(usuario):
        app.dependency_overrides[usuario_atual_ativo] = lambda: usuario
        return usuario

    yield _logar

    app.dependency_overrides.pop(usuario_atual_ativo, None)
