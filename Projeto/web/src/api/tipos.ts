// Contratos tipados à mão -- a maioria das rotas da API não declara
// response_model (só app/api/routes_casos.py o faz), então o OpenAPI não
// tem schema de resposta para gerar isso automaticamente. Ver a seção 1.3
// do plano de migração (fora de escopo desta fase, tratar como dívida).

export type RoleUsuario = "comum" | "administrador" | "superadministrador";

export type StatusCadastro = "pendente" | "aprovado" | "reprovado";

export interface UsuarioLogado {
  id: number;
  email: string;
  nome: string;
  role: RoleUsuario;
  status_cadastro: StatusCadastro;
  is_active: boolean;
  is_superuser: boolean;
  is_verified: boolean;
}

export interface ClienteCaso {
  id: number;
  nome_cliente: string;
  identificacao_caso: string | null;
  // Só dígitos, sem pontuação -- ver app/models/models.py::ClienteCaso.cnpj_cliente.
  cnpj_cliente: string | null;
  criado_em: string;
}

export interface EstatisticasDashboard {
  notas_processadas: number;
  pendentes: number;
  erros: number;
}

export type StatusNota = "pendente" | "processando" | "sucesso" | "erro" | "duplicado" | "evento";

export type TipoNota = "entrada" | "saida";

export interface NotaResumo {
  id: number;
  numero: string | null;
  tipo: TipoNota | null;
  emitente_nome: string | null;
  destinatario_nome: string | null;
  data_emissao: string | null;
  // Decimal serializado como string pela API -- nunca number. Formatar na
  // exibição, nunca fazer conta com esse campo direto no front.
  valor_total: string | null;
  status: StatusNota | null;
}

export interface ListaNotas {
  itens: NotaResumo[];
  total: number;
}

export interface ListaIdsNotas {
  ids: number[];
  total: number;
  limitado: boolean;
}

export interface ItemNotaDetalhe {
  id: number;
  numero_item: number | null;
  codigo_produto: string | null;
  descricao_original: string;
  ncm: string | null;
  cfop: string | null;
  unidade: string | null;
  // Decimal/quantidade serializados como string pela API -- ver NotaResumo.valor_total.
  quantidade: string | null;
  valor_unitario: string | null;
  valor_total: string | null;
  produto_canonico_id: number | null;
  produto_canonico_nome: string | null;
}

export interface NotaDetalhe {
  id: number;
  chave_acesso: string;
  tipo: TipoNota;
  numero: string | null;
  serie: string | null;
  data_emissao: string | null;
  emitente_cnpj: string | null;
  emitente_nome: string | null;
  destinatario_cnpj: string | null;
  destinatario_nome: string | null;
  valor_total: string | null;
  cliente_caso_id: number;
  status: StatusNota | null;
  arquivo_origem: string | null;
  itens: ItemNotaDetalhe[];
}

export interface UploadNotasResposta {
  status: string;
  lote_id: string;
  total_arquivos: number;
  task_ids: string[];
}

export interface ArquivoLoteProgresso {
  id: number;
  nome_arquivo: string;
  status: StatusNota | null;
  motivo_erro: string | null;
  nota_id: number | null;
}

export interface ProgressoLote {
  lote_id: string;
  total_arquivos: number;
  concluidos: number;
  com_erro: number;
  arquivos: ArquivoLoteProgresso[];
}

export interface LoteComErro {
  id: string;
  criado_em: string;
  usuario_nome: string | null;
  total_arquivos: number;
  arquivos_com_erro: number;
  /** Status do arquivo -> quantidade de arquivos do lote. */
  por_status?: Partial<Record<StatusNota, number>>;
}

export interface ListaLotesComErro {
  itens: LoteComErro[];
  total: number;
}

// -- Produtos (app/api/routes_produtos.py) --------------------------------

export type StatusRevisao = "pendente" | "confirmado" | "rejeitado";

export interface SugestaoNormalizacao {
  id: number;
  item_nota_id: number;
  descricao_original: string;
  produto_canonico_sugerido_id: number;
  nome_canonico: string;
  // Canônico em que o item está de fato vinculado (pode diferir da sugestão
  // quando a sugestão foi corrigida/rejeitada e o item reatribuído).
  produto_canonico_vinculado_id: number | null;
  nome_canonico_vinculado: string | null;
  item_ja_vinculado?: boolean;
  categoria: string | null;
  fornecedor: string | null;
  confianca: number;
  status: StatusRevisao;
  origem: OrigemSugestao;
  /** Por que a regra sugeriu (ou o que ela previu, no modo sombra). */
  motivo_triagem: string | null;
  criado_em: string;
}

export interface ListaSugestoes {
  itens: SugestaoNormalizacao[];
  total: number;
}

export interface ProdutoCanonico {
  id: number;
  nome_canonico: string;
  categoria: string | null;
  /** KG, PCT, UN ou CX: a unidade em que a contagem do produto é feita. */
  unidade_contagem?: string;
  itens_vinculados_count: number;
}

export interface ListaCanonicos {
  itens: ProdutoCanonico[];
  total: number;
}

export interface ResultadoTransferencia {
  destino_id: number;
  nome_canonico: string;
  // Conta TODAS as linhas de itens_nota movidas, inclusive de notas
  // canceladas -- pode ser maior que o itens_vinculados_count exibido na
  // tabela, que filtra por nota autorizada (app/api/routes_produtos.py).
  itens_movidos: number;
  sugestoes_repontadas: number;
  achados_repontados: number;
}

export interface DisparoNormalizacao {
  status: string;
  task_id: string;
}

// GET /api/produtos/normalizar/sem-sugestao: itens que a IA já tentou e não
// conseguiu sugerir (itens_nota.ia_sem_sugestao_em); não voltam no "Normalizar" comum.
export interface ItensSemSugestao {
  itens_marcados_sem_sugestao: number;
}

export interface NormalizacaoEmAndamento {
  task_id: string | null;
}

// app/workers/tasks.py::normalizar_produtos_pendentes. "falha_lote": um lote
// esgotou as 3 tentativas e a task parou (os lotes anteriores ficaram salvos;
// um novo disparo continua de onde parou). "ja_em_andamento": outra execução
// já tinha a trava do caso. "erro_inesperado" só acontece se uma exceção
// escapar do loop de lotes (bug), não é um caminho normal.
export interface ResultadoNormalizacao {
  status: "ok" | "falha_lote" | "falha_filtro" | "ja_em_andamento" | "erro_inesperado";
  descricoes_unicas?: number;
  itens_pendentes?: number;
  total_lotes?: number;
  lote_com_falha?: number;
  lotes_salvos?: number;
  produtos_canonicos_criados?: number;
  sugestoes_criadas?: number;
  // Sugestões de origem "regra" (agente fora de "desligado"); sem chamada à IA.
  sugestoes_regra?: number;
  itens_sem_resposta?: number;
  sugestoes_descartadas_marca?: number;
  itens_marcados_sem_sugestao?: number;
  // Só com filtro por nome (modal "Normalizar produtos pendentes").
  itens_aprovados_filtro?: number;
  itens_retidos_filtro?: number;
  descricoes_aprovadas_filtro?: number;
  motivo?: string;
}

// Publicado pela task a cada lote salvo (estado PROGRESS do Celery).
export interface ProgressoNormalizacao {
  lotes_salvos: number;
  total_lotes: number;
  sugestoes_criadas: number;
  itens_sem_resposta?: number;
  sugestoes_descartadas_marca?: number;
  itens_marcados_sem_sugestao?: number;
  itens_aprovados_filtro?: number;
  itens_retidos_filtro?: number;
}

export interface StatusNormalizacao {
  task_id: string;
  status: string;
  // Se a trava do caso ainda pertence a esta task (null sem cliente_caso_id).
  // false com status não final = task morta (worker reiniciado no meio).
  ativa: boolean | null;
  progresso: ProgressoNormalizacao | null;
  resultado: ResultadoNormalizacao | null;
}

// As rotas de revisão (confirmar/rejeitar/corrigir, unitárias e em lote)
// devolvem sempre HTTP 200 -- o campo "status" do corpo é que diz se deu
// certo. Ver comentário de app/api/routes_produtos.py::_revisar.
export interface ResultadoRevisao {
  status: "ok" | "erro";
  sugestao_id?: number;
  motivo?: string;
}

export interface ResultadoRevisaoLote {
  resultados: ResultadoRevisao[];
}

export interface ItemVinculado {
  id: number;
  nota_id: number;
  nota_numero: string | null;
  tipo: TipoNota;
  fornecedor: string | null;
  data_emissao: string | null;
  descricao_original: string;
  // Decimal serializado como string pela API -- ver NotaResumo.valor_total.
  quantidade: string | null;
  unidade: string | null;
  valor_unitario: string | null;
  valor_total: string | null;
}

export interface ListaItensVinculados {
  produto_canonico: { id: number; nome_canonico: string; categoria: string | null };
  itens: ItemVinculado[];
  total: number;
}

// -- Consulta (app/api/routes_consulta.py) --------------------------------

export type FinalidadeConsultaSql = "resposta" | "fontes" | "listagem";

export interface ConsultaExecutada {
  finalidade: FinalidadeConsultaSql;
  sql: string;
  colunas: string[];
  linhas: unknown[][];
  total_linhas: number;
  /** true quando total_linhas bateu no LIMIT da consulta -- pode haver mais linhas além das exibidas. */
  truncado: boolean;
}

export type EscolhaCanceladas = "excluir" | "incluir" | "somente";

export interface ResultadoConsulta {
  pergunta: string;
  /** Frase de resposta em PT-BR com os valores já preenchidos pelo backend
   * (app/core/resposta_consulta.py) -- nula quando a pergunta é de listagem
   * ou quando o modelo devolvido pela IA não pôde ser montado com segurança. */
  resposta: string | null;
  /** true quando o plano da IA pretendia uma frase-resposta (pergunta
   * objetiva), mesmo que `resposta` tenha ficado nula por não ter sido
   * possível montá-la com segurança -- usado para mostrar um aviso em vez
   * de simplesmente não mostrar nada. */
  resposta_pretendida: boolean;
  /** Todos os SQLs executados, juntos e legíveis (mesmo campo de auditoria
   * já existente, logs_auditoria.sql_gerado). */
  sql_gerado: string;
  /** Uma entrada por consulta do plano, na ordem em que foram executadas. */
  consultas: ConsultaExecutada[];
  colunas: string[];
  linhas: unknown[][];
  total_linhas: number;
  /** Espelha `consultas[principal].truncado` para a tabela exibida. */
  fontes_truncadas: boolean;
  /** Unidades de medida presentes no resultado. */
  unidades?: string[];
  /** Alerta sobre a contagem (ex.: totais desatualizados), exibido acima da resposta. */
  aviso_contagem?: string | null;
  /** Opção marcada e conferência feita pelo backend para toda a consulta. */
  canceladas?: EscolhaCanceladas;
  canceladas_conferida?: boolean;
  /** Alerta de divergência ou de opção não conferida. */
  aviso_canceladas?: string | null;
  /** Presente quando o catálogo de produtos enviado à IA foi reduzido por semelhança com a pergunta. */
  aviso_catalogo?: string | null;
  /** Itens fora da conta aguardando normalização de quantidade nos produtos consultados (ou no caso). */
  aviso_quantidade?: AvisoQuantidade | null;
}

export interface AvisoQuantidade {
  texto: string;
  itens_aguardando_quantidade: number;
  /** Ids dos canônicos filtrados pela consulta; vazio = caso inteiro. */
  produto_canonico_ids: number[];
}

// -- Usuários / Aprovação de Cadastros (app/api/routes_usuarios.py) -------

export interface UsuarioAdmin {
  id: number;
  nome: string;
  email: string;
  role: RoleUsuario;
  status_cadastro: StatusCadastro;
  is_active: boolean;
  // Cadastro aprovado e desativado -- calculado no backend
  // (app/api/routes_usuarios.py::_serializar).
  bloqueado: boolean;
  criado_em: string;
}

export interface SenhaRedefinida {
  usuario_id: number;
  senha_temporaria: string;
}

export interface ListaUsuarios {
  itens: UsuarioAdmin[];
  total: number;
}

// Aprovar/reprovar (unitário e em lote) devolvem sempre HTTP 200 -- ver
// comentário de app/api/routes_usuarios.py::_decidir_cadastro.
export interface ResultadoDecisaoCadastro {
  status: "ok" | "erro";
  usuario_id?: number;
  motivo?: string;
}

export interface ResultadoDecisaoCadastroLote {
  resultados: ResultadoDecisaoCadastro[];
}

// -- Auditoria (app/api/routes_auditoria.py) ------------------------------

export interface LogAuditoria {
  id: number;
  criado_em: string;
  usuario_nome: string;
  acao: string;
  resumo: string | null;
  pergunta_usuario: string | null;
  sql_gerado: string | null;
  reprocessamento_id: number | null;
}

export interface ListaLogsAuditoria {
  itens: LogAuditoria[];
  total: number;
}

// Item aprovado pelo filtro por nome de uma execução de normalização
// (log "normalizacao_filtro"). `similaridade` vem como texto decimal ("0.9190").
export interface AprovacaoFiltro {
  id: number;
  item_nota_id: number | null;
  descricao_original: string;
  termo_correspondente: string;
  similaridade: string;
  criado_em: string;
}

export interface ListaAprovacoesFiltro {
  itens: AprovacaoFiltro[];
  total: number;
}

// -- Reprocessamentos (app/api/routes_reprocessamentos.py) ------------------

export type StatusReprocessamento = "na_fila" | "em_andamento" | "concluido" | "falhou";

/** Resumo gravado por app/reprocessamento/registro.py (campos opcionais: outros reprocessamentos podem trazer outros). */
export interface ResultadoReprocessamento {
  notas_processadas?: number;
  notas_com_problema?: number;
  problemas?: unknown[];
  eventos_atualizados?: number;
  eventos_duplicados?: number;
  eventos_documento_atualizados?: number;
  cancelamentos_retroativos?: number;
  casos_recalculados?: number;
  [chave: string]: unknown;
}

export interface ExecucaoReprocessamento {
  id: number;
  nome: string;
  descricao: string | null;
  escopo: "todos" | "caso";
  cliente_caso_id: number | null;
  cliente_caso_nome: string | null;
  disparado_por: string;
  status: StatusReprocessamento;
  iniciado_em: string | null;
  terminado_em: string | null;
  duracao_segundos: number | null;
  resultado: ResultadoReprocessamento | null;
  erro: string | null;
  origem_id: number | null;
  em_andamento: boolean;
}


export interface GrupoDescricao {
  descricao_original: string;
  marca: string | null;
  produto_canonico_id: number | null;
  nome_canonico: string | null;
  itens: number;
  notas: number;
  primeira_emissao: string | null;
  ultima_emissao: string | null;
  sugestoes_pendentes: number;
  contagem: {
    entrou: number;
    devolucao_descontada: number;
    saiu: number;
    fora: number;
    sem_calculo: number;
  };
  motivo_fora_mais_frequente: { codigo: string; rotulo: string; itens: number } | null;
}

export interface ListaGruposDescricao {
  itens: GrupoDescricao[];
  total: number;
}

// -- Agente de normalização (app/agente/) ---------------------------------

export type OrigemSugestao = "ia" | "regra";
export type ModoAgente = "desligado" | "sombra" | "ativo";
export type StatusRegraVocabulario = "proposta" | "ativa" | "rejeitada" | "desativada";

export interface PreviaRegraVocabulario {
  itens_tocados: number;
  conflitos: number;
  pendentes_resolvidos: number;
  itens_em_conflito: number[];
}

export interface RegraVocabulario {
  id: number;
  termo_origem: string;
  termo_destino: string;
  status: StatusRegraVocabulario;
  sugestao_origem_id: number | null;
  descricao_origem: string | null;
  nome_canonico_origem: string | null;
  previa: PreviaRegraVocabulario | null;
  motivo_rejeicao: string | null;
  substitui_regra_id: number | null;
  vezes_usada: number;
  revisado_em: string | null;
  criado_em: string;
}

export interface ListaRegrasVocabulario {
  itens: RegraVocabulario[];
  total: number;
}

export interface CicloAgente {
  id: number;
  modo: ModoAgente;
  disparo: "automatico" | "manual";
  status: string;
  iniciado_em: string;
  encerrado_em: string | null;
  chaves_pendentes: number;
  itens_pendentes: number;
  resolvidas_sim_exato: number;
  resolvidas_vocabulario: number;
  sugestoes_regra: number;
  enviadas_ia: number;
  sugestoes_ia: number;
  chamadas_ia: number;
  tokens_entrada: number;
  tokens_saida: number;
  tokens_cache_criacao: number;
  tokens_cache_leitura: number;
}

export interface AcertoPorOrigem {
  revisadas: number;
  acertos: number;
}

export interface MetricasAgente {
  modo: ModoAgente;
  disparo: "automatico" | "manual";
  ciclos: CicloAgente[];
  acerto: Record<OrigemSugestao, AcertoPorOrigem>;
  regras: Record<StatusRegraVocabulario, number>;
}
