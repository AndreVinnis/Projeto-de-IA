from datetime import datetime
from enum import Enum

from fastapi_users.db import SQLAlchemyBaseUserTable
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class TipoNota(str, Enum):
    ENTRADA = "entrada"
    SAIDA = "saida"


class SituacaoNota(str, Enum):
    AUTORIZADA = "autorizada"
    CANCELADA = "cancelada"


class Nota(Base):
    """Uma NF-e (cabeçalho). 1 XML = 1 registro aqui."""

    __tablename__ = "notas"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Chave de acesso: identificador único e verificável na SEFAZ (44 dígitos)
    chave_acesso = Column(String(44), unique=True, nullable=False, index=True)
    tipo = Column(SAEnum(TipoNota), nullable=False, index=True)
    numero = Column(String(20), nullable=True)
    serie = Column(String(10), nullable=True)
    data_emissao = Column(DateTime, nullable=True)
    emitente_cnpj = Column(String(14), nullable=True, index=True)
    emitente_nome = Column(String(255), nullable=True)
    destinatario_cnpj = Column(String(14), nullable=True, index=True)
    destinatario_nome = Column(String(255), nullable=True)
    valor_total = Column(Numeric(14, 2), nullable=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=True, index=True)
    arquivo_origem = Column(String(500), nullable=True)  # nome do XML original
    # Default AUTORIZADA: só o evento de cancelamento (tpEvento 110111,
    # registrado pelo Sefaz) muda para CANCELADA -- ver app/workers/tasks.py.
    # Reconciliação e qualquer soma/contagem de valor devem filtrar por
    # AUTORIZADA, senão nota cancelada infla o lado entrada ou saída.
    situacao = Column(SAEnum(SituacaoNota), nullable=False, default=SituacaoNota.AUTORIZADA, index=True)
    cancelada_em = Column(DateTime, nullable=True)
    # Campos de auditoria da contagem (ide/transp da NF-e). Todos nullable:
    # notas importadas antes deles existirem só os ganham via
    # app/scripts/reprocessar_campos_auditoria.py.
    tp_nf = Column(SmallInteger, nullable=True)  # tpNF: 0=entrada, 1=saída (do ponto de vista do emitente)
    fin_nfe = Column(SmallInteger, nullable=True)  # finNFe: 1=normal, 2=complementar, 3=ajuste, 4=devolução
    natureza_operacao = Column(String(120), nullable=True)  # natOp
    modalidade_frete = Column(SmallInteger, nullable=True)  # modFrete
    # True se o XML traz transportadora, veículo ou reboque; None = não
    # informado/nota ainda não reprocessada.
    tem_transporte = Column(Boolean, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)

    itens = relationship("ItemNota", back_populates="nota", cascade="all, delete-orphan")
    referencias = relationship(
        "NotaReferencia", back_populates="nota", cascade="all, delete-orphan"
    )


class NotaReferencia(Base):
    """Chave de outra NF-e citada por esta nota (ide/NFref/refNFe) -- é assim
    que uma devolução aponta para a compra que está desfazendo."""

    __tablename__ = "notas_referencias"
    __table_args__ = (
        UniqueConstraint("nota_id", "chave_referenciada", name="uq_nota_referencia_nota_chave"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    nota_id = Column(Integer, ForeignKey("notas.id", ondelete="CASCADE"), nullable=False)
    chave_referenciada = Column(String(44), nullable=False, index=True)

    nota = relationship("Nota", back_populates="referencias")


class ItemNota(Base):
    """Cada <det> dentro da NF-e (um produto/linha)."""

    __tablename__ = "itens_nota"

    id = Column(Integer, primary_key=True, autoincrement=True)
    nota_id = Column(Integer, ForeignKey("notas.id"), nullable=False, index=True)
    numero_item = Column(Integer, nullable=True)  # atributo nItem do <det>
    codigo_produto = Column(String(60), nullable=True)  # cProd
    descricao_original = Column(String(500), nullable=False)  # xProd
    ncm = Column(String(8), nullable=True, index=True)
    cfop = Column(String(4), nullable=True, index=True)
    unidade = Column(String(10), nullable=True)
    quantidade = Column(Numeric(14, 4), nullable=True)
    valor_unitario = Column(Numeric(14, 4), nullable=True)
    valor_total = Column(Numeric(14, 2), nullable=True)
    # Campos de auditoria da contagem (prod/cEAN, cEANTrib, uTrib, qTrib).
    # cean/cean_trib guardam o texto como veio ("SEM GTIN" inclusive); a
    # limpeza é de app/contagem/gtin.py.
    cean = Column(String(14), nullable=True)
    cean_trib = Column(String(14), nullable=True)
    unidade_trib = Column(String(10), nullable=True)
    quantidade_trib = Column(Numeric(15, 4), nullable=True)
    # Marca determinística (nunca decidida pela IA): valor, de onde veio
    # ("descricao" | "gtin") e a evidência em texto.
    marca = Column(String(80), nullable=True)
    marca_origem = Column(String(20), nullable=True)
    marca_evidencia = Column(String(500), nullable=True)
    # Marca de "a IA tentou e não conseguiu sugerir" (sem resposta, sem canônico
    # nem novo, marca no nome, nome que não cabe, marca diferente). Tira o item
    # da fila de normalização até alguém pedir para tentar de novo; é limpa ao
    # ligar o item a um canônico. SugestaoNormalizacao não serve para isso:
    # produto_canonico_sugerido_id é NOT NULL.
    ia_sem_sugestao_em = Column(DateTime, nullable=True)
    ia_sem_sugestao_motivo = Column(String(40), nullable=True)

    produto_canonico_id = Column(
        Integer, ForeignKey("produtos_canonicos.id"), nullable=True, index=True
    )

    nota = relationship("Nota", back_populates="itens")
    produto_canonico = relationship("ProdutoCanonico", back_populates="itens")


class ProdutoCanonico(Base):
    """
    Produto 'normalizado'. Várias descrições diferentes de itens (xProd)
    apontam para o mesmo produto_canonico após normalização por IA +
    revisão humana.

    Escopado por cliente_caso_id: cada caso tem seu próprio catálogo de
    canônicos, para não misturar vocabulário/dados de produto entre clientes
    distintos (ver AchadoReconciliacao, que já assume esse mesmo escopo).
    """

    __tablename__ = "produtos_canonicos"
    __table_args__ = (
        UniqueConstraint("cliente_caso_id", "nome_canonico", name="uq_produto_canonico_caso_nome"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    nome_canonico = Column(String(255), nullable=False, index=True)
    categoria = Column(String(120), nullable=True, index=True)
    # Vetor de embedding serializado como float32 (numpy .tobytes(); ler de
    # volta com numpy.frombuffer(embedding, dtype=np.float32) -- ver
    # app/ai/embeddings.py::serializar_embedding/desserializar_embedding).
    embedding = Column(LargeBinary, nullable=True)
    # Identificador do modelo Gemini que gerou `embedding` (ex:
    # "gemini-embedding-001"). Necessário para nunca comparar por cosseno
    # vetores gerados por modelos diferentes: ao trocar
    # settings.gemini_embedding_model, embeddings com embedding_modelo
    # antigo são ignorados pelo pré-filtro até serem regerados (ver
    # app/scripts/backfill_embeddings.py).
    embedding_modelo = Column(String(120), nullable=True)
    marca = Column(String(80), nullable=True)
    # Unidade em que o produto é contado: KG | PCT | UN | CX. Com PCT/UN/CX o
    # fator de contagem_itens vira "unidades de contagem por unidade comercial".
    unidade_contagem = Column(String(5), nullable=False, default="KG", server_default="KG")
    criado_em = Column(DateTime, default=datetime.utcnow)

    cliente_caso = relationship("ClienteCaso")
    itens = relationship("ItemNota", back_populates="produto_canonico")


class StatusRevisao(str, Enum):
    PENDENTE = "pendente"
    CONFIRMADO = "confirmado"
    REJEITADO = "rejeitado"


class SugestaoNormalizacao(Base):
    """
    Sugestão (da IA ou de uma regra do agente) de que um item pertence a um
    produto_canonico, aguardando (ou já com) revisão humana obrigatória.
    """

    __tablename__ = "sugestoes_normalizacao"
    __table_args__ = (Index("ix_sugestoes_normalizacao_ciclo_id", "ciclo_id"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    item_nota_id = Column(Integer, ForeignKey("itens_nota.id"), nullable=False, index=True)
    produto_canonico_sugerido_id = Column(
        Integer, ForeignKey("produtos_canonicos.id"), nullable=False
    )
    confianca = Column(Numeric(5, 4), nullable=False)  # 0.0000 a 1.0000
    status = Column(SAEnum(StatusRevisao), default=StatusRevisao.PENDENTE, index=True)
    revisado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    revisado_em = Column(DateTime, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)

    # Agente de normalização (app/agente/).
    # 'ia' | 'regra'
    origem = Column(String(5), nullable=False, default="ia", server_default="ia")
    classe_triagem = Column(String(12), nullable=True)
    motivo_triagem = Column(String(500), nullable=True)
    # Previsão da regra, gravada também quando a sugestão é da IA (modo sombra).
    canonico_previsto_id = Column(
        Integer,
        ForeignKey("produtos_canonicos.id", name="fk_sugestoes_canonico_previsto"),
        nullable=True,
    )
    regras_aplicadas = Column(Text, nullable=True)  # JSON: ids de RegraVocabulario
    mapeamentos_ia = Column(Text, nullable=True)  # JSON: lista de {de, para}
    # Resultado da primeira revisão humana, congelado pelo crítico.
    primeira_revisao_status = Column(String(10), nullable=True)
    primeira_revisao_canonico_id = Column(
        Integer,
        ForeignKey("produtos_canonicos.id", name="fk_sugestoes_primeira_revisao_canonico"),
        nullable=True,
    )
    primeira_revisao_em = Column(DateTime, nullable=True)
    ciclo_id = Column(
        Integer,
        ForeignKey("ciclos_agente.id", name="fk_sugestoes_ciclo", ondelete="SET NULL"),
        nullable=True,
    )


class CicloAgente(Base):
    """
    Uma execução da normalização com o agente ligado (modo sombra ou ativo),
    com os contadores usados nas métricas. Ver app/agente/ganchos.py.
    """

    __tablename__ = "ciclos_agente"
    __table_args__ = (Index("ix_ciclos_agente_caso_inicio", "cliente_caso_id", "iniciado_em"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False)
    modo = Column(String(10), nullable=False)  # 'sombra' | 'ativo'
    disparo = Column(String(10), nullable=False)  # 'automatico' | 'manual'
    iniciado_em = Column(DateTime, default=datetime.utcnow, nullable=False)
    encerrado_em = Column(DateTime, nullable=True)
    # em_andamento | ok | vazio | falha_lote | falha_filtro | erro_inesperado | interrompida
    status = Column(String(30), nullable=False, default="em_andamento", server_default="em_andamento")
    # chaves_pendentes, resolvidas_* e enviadas_ia contam chaves; os demais, itens.
    chaves_pendentes = Column(Integer, nullable=False, default=0, server_default="0")
    itens_pendentes = Column(Integer, nullable=False, default=0, server_default="0")
    resolvidas_sim_exato = Column(Integer, nullable=False, default=0, server_default="0")
    resolvidas_vocabulario = Column(Integer, nullable=False, default=0, server_default="0")
    sugestoes_regra = Column(Integer, nullable=False, default=0, server_default="0")
    enviadas_ia = Column(Integer, nullable=False, default=0, server_default="0")
    sugestoes_ia = Column(Integer, nullable=False, default=0, server_default="0")
    chamadas_ia = Column(Integer, nullable=False, default=0, server_default="0")
    tokens_entrada = Column(Integer, nullable=False, default=0, server_default="0")
    tokens_saida = Column(Integer, nullable=False, default=0, server_default="0")
    tokens_cache_criacao = Column(Integer, nullable=False, default=0, server_default="0")
    tokens_cache_leitura = Column(Integer, nullable=False, default=0, server_default="0")
    task_id = Column(String(155), nullable=True)


class RegraVocabulario(Base):
    """
    Substituição de termo aprendida das sugestões aprovadas (T1 -> TIPO 1).
    O agente só cria regra 'proposta'; um administrador ativa ou rejeita.
    Nunca é apagada, só desativada. Vale apenas para o caso.
    """

    __tablename__ = "regras_vocabulario"
    __table_args__ = (
        Index("ix_regras_vocabulario_caso_status", "cliente_caso_id", "status"),
        Index("ix_regras_vocabulario_caso_origem", "cliente_caso_id", "termo_origem"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False)
    termo_origem = Column(String(120), nullable=False)
    termo_destino = Column(String(120), nullable=False)
    # 'proposta' | 'ativa' | 'rejeitada' | 'desativada'
    status = Column(String(12), nullable=False, default="proposta", server_default="proposta")
    sugestao_origem_id = Column(
        Integer, ForeignKey("sugestoes_normalizacao.id", ondelete="SET NULL"), nullable=True
    )
    previa = Column(Text, nullable=True)  # JSON do último resultado da prévia
    motivo_rejeicao = Column(String(500), nullable=True)
    substitui_regra_id = Column(Integer, ForeignKey("regras_vocabulario.id"), nullable=True)
    criado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)  # NULL = agente
    revisado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    revisado_em = Column(DateTime, nullable=True)
    vezes_usada = Column(Integer, nullable=False, default=0, server_default="0")
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class TipoAchado(str, Enum):
    VENDA_SEM_ESTOQUE = "venda_sem_estoque"
    PRODUTO_SEM_ENTRADA = "produto_sem_entrada"
    DIVERGENCIA_NOME = "divergencia_nome"
    SALDO_NEGATIVO = "saldo_negativo"
    OUTRO = "outro"


class AchadoReconciliacao(Base):
    """
    Resultado do motor de reconciliação (lógica determinística).
    A IA nunca escreve aqui diretamente -- apenas lê e explica em texto.
    """

    __tablename__ = "achados_reconciliacao"

    id = Column(Integer, primary_key=True, autoincrement=True)
    produto_canonico_id = Column(Integer, ForeignKey("produtos_canonicos.id"), nullable=False, index=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    tipo = Column(SAEnum(TipoAchado), nullable=False, index=True)
    quantidade_entrada = Column(Numeric(14, 4), default=0)
    quantidade_saida = Column(Numeric(14, 4), default=0)
    saldo = Column(Numeric(14, 4), default=0)
    periodo_inicio = Column(DateTime, nullable=True)
    periodo_fim = Column(DateTime, nullable=True)
    detalhes = Column(Text, nullable=True)  # JSON serializado com notas/itens envolvidos
    criado_em = Column(DateTime, default=datetime.utcnow)


class ClienteCaso(Base):
    """Cliente do escritório / caso jurídico, para controle de acesso."""

    __tablename__ = "clientes_casos"

    id = Column(Integer, primary_key=True, autoincrement=True)
    nome_cliente = Column(String(255), nullable=False)
    identificacao_caso = Column(String(120), nullable=True)
    # Só dígitos, sem pontuação -- mesmo formato que
    # app/parsers/nfe_parser.py::classificar_tipo já normaliza antes de
    # comparar. Nullable porque casos criados antes deste campo não têm
    # CNPJ ainda; upload de XML fica bloqueado até o caso ser editado com um.
    cnpj_cliente = Column(String(14), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)


class StatusProcessamento(str, Enum):
    PENDENTE = "pendente"
    PROCESSANDO = "processando"
    SUCESSO = "sucesso"
    ERRO = "erro"
    DUPLICADO = "duplicado"
    # Arquivo era um evento de NF-e (cancelamento, carta de correção etc.),
    # não uma nota -- não pode reusar SUCESSO, ou o card "Notas processadas"
    # do dashboard contaria evento como nota (ver app/api/routes_dashboard.py).
    EVENTO = "evento"


class Lote(Base):
    """
    Um lote de upload de XMLs (0..N arquivos), disparado por uma chamada de
    POST /upload. Antes da Etapa 3, o lote_id era um UUID devolvido na
    resposta e descartado -- sem persistir aqui, os cards do dashboard e o
    progresso por lote não têm fonte de dados.
    """

    __tablename__ = "lotes"

    id = Column(String(36), primary_key=True)  # uuid4 gerado na rota de upload
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    cnpj_cliente = Column(String(14), nullable=False)
    total_arquivos = Column(Integer, nullable=False)
    criado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow)

    arquivos = relationship("ArquivoLote", back_populates="lote", cascade="all, delete-orphan")


class ArquivoLote(Base):
    """
    Um arquivo XML dentro de um lote, com o status do seu processamento.

    O status fica aqui, e não em Nota, de propósito: um XML que falha no
    parser nunca vira uma Nota, mas o registro do erro (motivo_erro) precisa
    existir mesmo sem nota associada -- é esta linha que alimenta o badge de
    status por nota e os 3 cards do dashboard.
    """

    __tablename__ = "arquivos_lote"

    id = Column(Integer, primary_key=True, autoincrement=True)
    lote_id = Column(String(36), ForeignKey("lotes.id"), nullable=False, index=True)
    nome_arquivo = Column(String(500), nullable=False)
    task_id = Column(String(155), nullable=True)  # id da task Celery, preenchido após o enfileiramento
    status = Column(SAEnum(StatusProcessamento), default=StatusProcessamento.PENDENTE, index=True)
    motivo_erro = Column(Text, nullable=True)
    nota_id = Column(Integer, ForeignKey("notas.id"), nullable=True, index=True)
    criado_em = Column(DateTime, default=datetime.utcnow)

    lote = relationship("Lote", back_populates="arquivos")


class EventoNFe(Base):
    """
    Um evento de NF-e (cancelamento, carta de correção, manifestação do
    destinatário etc.) -- XML separado do XML da nota, vinculado a ela pela
    chave de acesso. Guarda TODO evento que chegar, mesmo sem a Nota
    correspondente ainda existir (nota_id fica nulo até a nota ser
    importada) e mesmo quando o Sefaz rejeitou o evento (cstat fora de
    {135, 136, 155}) -- só o worker decide se o efeito é aplicado.

    Não referencia ArquivoLote.nota_id: um arquivo de evento nunca preenche
    esse campo (ver app/workers/tasks.py), então o rastro do arquivo que
    originou o evento vive aqui, em arquivo_lote_id.
    """

    __tablename__ = "eventos_nfe"
    __table_args__ = (
        UniqueConstraint(
            "cliente_caso_id",
            "chave_acesso",
            "tipo_evento",
            "numero_sequencia",
            "cstat",
            "protocolo",
            "chave_referenciadora",
            name="uq_evento_caso_chave_tipo_seq_cstat_prot",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    chave_acesso = Column(String(44), nullable=False, index=True)
    tipo_evento = Column(String(6), nullable=False, index=True)
    numero_sequencia = Column(Integer, nullable=False, default=1)
    descricao_evento = Column(String(255), nullable=True)
    data_evento = Column(DateTime, nullable=True)
    justificativa = Column(Text, nullable=True)
    tp_amb = Column(String(1), nullable=True)
    # Nunca NULL (mesmo motivo do cstat abaixo): "" quando o evento ainda não
    # tem protocolo. Entra na unicidade porque vários eventos da mesma chave
    # (ex: 410300) podem ter tipo, sequência e cStat iguais.
    protocolo = Column(String(20), nullable=False, default="", server_default="")
    # Chave da NF-e que referencia a nota deste evento (evento 410300);
    # "" nos demais tipos.
    chave_referenciadora = Column(String(44), nullable=False, default="", server_default="")
    # Chave do documento de transporte (chCTe/chMDFe do detEvento) nos eventos
    # de vinculação/cancelamento 6106xx etc.; NULL nos demais. Pareia o
    # cancelamento com a vinculação do mesmo documento.
    chave_documento = Column(String(44), nullable=True)
    # String(3) do cStat do retEvento -- NUNCA gravado como NULL (worker
    # normaliza para "" quando não há retEvento ainda), porque MySQL/SQLite
    # não aplicam UNIQUE entre linhas com NULL na coluna: um pedido de
    # cancelamento sem protocolo reenviado várias vezes duplicaria a linha.
    cstat = Column(String(3), nullable=False, default="")
    motivo = Column(String(255), nullable=True)
    nota_id = Column(Integer, ForeignKey("notas.id"), nullable=True, index=True)
    arquivo_lote_id = Column(Integer, ForeignKey("arquivos_lote.id"), nullable=True)
    aplicado = Column(Boolean, nullable=False, default=False, index=True)
    arquivo_origem = Column(String(500), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)


class ContagemItem(Base):
    """
    Resultado, por item de nota, do cálculo determinístico da contagem
    (conversão para quilos, entrou/devolução/fora). Tabela derivada: pode ser
    apagada e regravada por caso a qualquer momento a partir de itens_nota.
    """

    __tablename__ = "contagem_itens"

    item_nota_id = Column(
        Integer, ForeignKey("itens_nota.id", ondelete="CASCADE"), primary_key=True
    )
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    # 'entrou' | 'saiu' | 'devolucao_descontada' | 'fora'
    situacao = Column(String(30), nullable=False)
    motivo = Column(String(500), nullable=True)
    quantidade_convertida = Column(Numeric(15, 4), nullable=True)
    unidade_final = Column(String(10), nullable=True)
    fator_descricao = Column(String(255), nullable=True)
    quantidade_descontada = Column(Numeric(15, 4), nullable=True)
    # Item de compra de onde a devolução foi descontada.
    item_compra_id = Column(Integer, ForeignKey("itens_nota.id", ondelete="SET NULL"), nullable=True)
    # Produto canônico EFETIVO da linha no momento do cálculo: o do item de
    # compra para 'devolucao_descontada' (coalesce com o do próprio item), o do
    # próprio item nas demais. Permite ao NL→SQL somar quilos por produto sem
    # reproduzir o casamento devolução↔compra. Mudança de vínculo de canônico
    # dispara recálculo do caso.
    produto_canonico_id = Column(
        Integer, ForeignKey("produtos_canonicos.id", ondelete="SET NULL"), nullable=True, index=True
    )
    alertas = Column(Text, nullable=True)  # lista JSON de textos de alerta
    # Papel do item na conta (sentido.PAPEIS): compra, devolucao_ao_fornecedor,
    # devolucao_de_venda, venda ou fora.
    papel = Column(String(30), nullable=True)
    # Código estável do motivo (app/contagem/motivos.py); o texto fica em `motivo`.
    motivo_codigo = Column(String(40), nullable=True)
    # unidade final por unidade comercial usado na conversão (KG por uCom quando
    # unidade_final = KG; pacotes por uCom quando PCT...). O texto fica em
    # fator_descricao.
    fator = Column(Numeric(15, 6), nullable=True)
    # De onde veio o fator: uCom | uTrib | descricao | regra | unidade_igual.
    origem_fator = Column(String(20), nullable=True)
    # Regra de conversão aplicada (origem_fator = regra) e o escopo dela.
    regra_conversao_id = Column(
        Integer, ForeignKey("regras_conversao.id", ondelete="SET NULL"), nullable=True
    )
    regra_escopo = Column(String(20), nullable=True)
    # Código ORIGINAL da conversão quando o item vai para a fila de normalização
    # de quantidade (unidade_sem_conversao, embalagem_com_contador...).
    motivo_conversao = Column(String(40), nullable=True)
    # Sugestão de fator para a fila (nunca aplicada sozinha): fator, unidade,
    # confiança ('media' | 'baixa') e a evidência em texto.
    fator_sugerido = Column(Numeric(15, 6), nullable=True)
    unidade_sugerida = Column(String(10), nullable=True)
    confianca_sugestao = Column(String(10), nullable=True)
    evidencia_sugestao = Column(String(500), nullable=True)
    # Peso (kg) lido da descrição: assinatura do grupo na fila.
    peso_lido_kg = Column(Numeric(15, 6), nullable=True)
    calculado_em = Column(DateTime, default=datetime.utcnow)

    item = relationship("ItemNota", foreign_keys=[item_nota_id])


class RoleUsuario(str, Enum):
    COMUM = "comum"
    ADMINISTRADOR = "administrador"
    # Tudo do administrador + redefinir senha de qualquer usuário, bloquear
    # qualquer usuário e alterar papéis (ver app/core/auth.py).
    SUPERADMINISTRADOR = "superadministrador"


class StatusCadastro(str, Enum):
    PENDENTE = "pendente"
    APROVADO = "aprovado"
    REPROVADO = "reprovado"


class Usuario(SQLAlchemyBaseUserTable[int], Base):
    """
    Advogado/usuário do sistema. Autenticação via fastapi-users -- os
    campos email, hashed_password, is_active, is_superuser e is_verified
    vêm de SQLAlchemyBaseUserTable.

    `is_active` funciona como o "aprovado para logar": nasce False no
    registro e só vira True quando um administrador aprova o cadastro
    (ver app/core/auth.py e app/api/routes_auth.py).
    """

    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nome = Column(String(255), nullable=False)
    role = Column(SAEnum(RoleUsuario), nullable=False, default=RoleUsuario.COMUM, index=True)
    status_cadastro = Column(
        SAEnum(StatusCadastro), nullable=False, default=StatusCadastro.PENDENTE, index=True
    )
    aprovado_por_usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    aprovado_em = Column(DateTime, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)


class ExecucaoReprocessamento(Base):
    """
    Uma execução de reprocessamento de dados já importados (registro em
    app/reprocessamento/registro.py). `escopo` é explícito porque um caso
    excluído zera cliente_caso_id (SET NULL) e isso não pode passar a
    significar "todos". `disparado_por_id` NULL = sistema (deploy).
    Status é String (não enum MySQL) para novos valores não exigirem
    migration: na_fila, em_andamento, concluido, falhou.
    """

    __tablename__ = "execucoes_reprocessamento"

    id = Column(Integer, primary_key=True, autoincrement=True)
    nome = Column(String(120), nullable=False, index=True)
    escopo = Column(String(10), nullable=False)  # "todos" | "caso"
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id", ondelete="SET NULL"), nullable=True)
    disparado_por_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    origem_id = Column(Integer, ForeignKey("execucoes_reprocessamento.id"), nullable=True)
    status = Column(String(20), nullable=False)
    iniciado_em = Column(DateTime, nullable=False, default=datetime.utcnow)
    terminado_em = Column(DateTime, nullable=True)
    resultado = Column(Text, nullable=True)  # JSON
    erro = Column(Text, nullable=True)


class LogAuditoria(Base):
    """
    Log obrigatório: quem consultou o quê, quando, e (para consultas de IA)
    a pergunta em linguagem natural + SQL gerado + resultado.
    """

    __tablename__ = "logs_auditoria"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # NULL = log gerado pelo sistema (ex.: reprocessamento automático no deploy)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True, index=True)
    acao = Column(String(120), nullable=False)  # ex: "consulta_ia", "upload_xml", "login"
    pergunta_usuario = Column(Text, nullable=True)
    sql_gerado = Column(Text, nullable=True)
    resultado_resumo = Column(Text, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)
    # Liga as linhas de log de um reprocessamento à execução
    reprocessamento_id = Column(Integer, ForeignKey("execucoes_reprocessamento.id"), nullable=True)


class AprovacaoFiltroNormalizacao(Base):
    """
    Item aprovado pelo filtro por nome antes da normalização
    (app/contagem/filtro_nomes.py): uma linha por item que foi autorizado a
    seguir para a IA. A execução do filtro (nomes digitados, limite, totais)
    fica no LogAuditoria "normalizacao_filtro" apontado aqui; a lista de
    itens não cabe no resultado_resumo dele.

    Auditoria sobrevive à exclusão do caso: item e caso viram NULL e a
    descrição copiada no momento da aprovação continua contando a história.
    """

    __tablename__ = "aprovacoes_filtro_normalizacao"

    id = Column(Integer, primary_key=True, autoincrement=True)
    log_auditoria_id = Column(Integer, ForeignKey("logs_auditoria.id"), nullable=False, index=True)
    cliente_caso_id = Column(
        Integer, ForeignKey("clientes_casos.id", ondelete="SET NULL"), nullable=True, index=True
    )
    item_nota_id = Column(Integer, ForeignKey("itens_nota.id", ondelete="SET NULL"), nullable=True, index=True)
    descricao_original = Column(String(500), nullable=False)
    termo_correspondente = Column(String(200), nullable=False)
    similaridade = Column(Numeric(5, 4), nullable=False)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)


class RegraConversao(Base):
    """
    Regra de conversão de quantidade criada por um humano (nunca pela IA nem
    por sinal automático). É ENTRADA do recálculo da contagem, como o vínculo
    de canônico: contagem_itens continua derivada. Nunca é apagada, só
    desativada; alterar = desativar a antiga e criar a nova com
    `substitui_regra_id`.

    Escopos: `item` (um item), `produto_unidade` (canônico + família de uCom) e
    `caso_unidade` (família de uCom no caso, só para o que a conversão
    automática deixaria fora). O cálculo está em app/contagem/regras_conversao.py.
    """

    __tablename__ = "regras_conversao"

    id = Column(Integer, primary_key=True, autoincrement=True)
    cliente_caso_id = Column(Integer, ForeignKey("clientes_casos.id"), nullable=False, index=True)
    # 'item' | 'produto_unidade' | 'caso_unidade'
    escopo = Column(String(20), nullable=False)
    item_nota_id = Column(Integer, ForeignKey("itens_nota.id", ondelete="CASCADE"), nullable=True)
    produto_canonico_id = Column(
        Integer, ForeignKey("produtos_canonicos.id", ondelete="SET NULL"), nullable=True
    )
    # _unidade_base(uCom): FD, CX, PCT, KG...
    familia_unidade = Column(String(20), nullable=True)
    contador = Column(Integer, nullable=True)
    # 'qualquer' | 'sem' | 'exato'
    contador_modo = Column(String(10), nullable=False, default="qualquer", server_default="qualquer")
    # 'descricao' | 'fixo' | 'nenhum'
    origem_peso = Column(String(12), nullable=False, default="nenhum", server_default="nenhum")
    peso_kg_fixo = Column(Numeric(15, 6), nullable=True)
    unidades_por_embalagem = Column(Numeric(15, 6), nullable=True)
    usar_contador = Column(Boolean, nullable=False, default=False, server_default="0")
    # 'KG' | 'PCT' | 'UN' | 'CX'
    unidade_alvo = Column(String(10), nullable=False)
    ativa = Column(Boolean, nullable=False, default=True, server_default="1", index=True)
    observacao = Column(String(500), nullable=True)
    substitui_regra_id = Column(Integer, ForeignKey("regras_conversao.id"), nullable=True)
    criado_por_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, nullable=False)
    desativada_por_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    desativada_em = Column(DateTime, nullable=True)
