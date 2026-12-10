import { baixarArquivoGet, baixarArquivoPost, get, post } from "./cliente";

// Contratos de app/api/routes_contagem.py. Quantidades vêm como string decimal
// (nunca number): formatar só na exibição, ver utilitarios/formatarDecimal.ts.

export type SentidoContagem = "entrada" | "saida";
export type SituacaoContagem = "entrou" | "devolucao_descontada" | "saiu" | "fora";
export type FormatoExportacao = "csv" | "xlsx";

export interface FiltrosContagem {
  clienteCasoId?: number;
  cnpj?: string;
  dataInicio?: string;
  dataFim?: string;
  produtoCanonicoId?: number;
  sentido?: SentidoContagem;
  situacao?: SituacaoContagem;
  /** Só itens com alertas (listagem e exportação). */
  comAlerta?: boolean;
}

export interface ResumoPorAno {
  ano: number | null;
  /** Entradas brutas (= bruto). */
  entradas_brutas: string;
  /** Devoluções de compra (= devolvido). A SEFAZ conta como saída. */
  devolucoes_compra: string;
  vendas: string;
  bruto: string;
  devolvido: string;
  liquido: string;
}

export interface ResumoProduto {
  produto_canonico_id: number | null;
  produto: string;
  marca: string | null;
  unidade: string | null;
  entradas_brutas: string;
  devolucoes_compra: string;
  vendas: string;
  bruto: string;
  devolvido: string;
  liquido: string;
  itens_fora: number;
  /** Itens fora da conta aguardando normalização de quantidade (mesmo número em todas as linhas do produto). */
  itens_aguardando_quantidade?: number;
  /** O total do produto está incompleto: há itens aguardando normalização de quantidade. */
  total_parcial?: boolean;
  por_ano: ResumoPorAno[];
}

export interface ResumoContagem {
  cliente_caso_id: number | null;
  calculado: boolean;
  calculado_em: string | null;
  /** Última falha de recálculo ainda não superada por um sucesso (app/core/trava_contagem.py). */
  ultima_falha?: { texto: string; em: string } | null;
  /** Itens do escopo sem linha de contagem (importados depois do último cálculo). */
  itens_sem_calculo?: number;
  /** Itens do escopo (caso/CNPJ) fora da conta aguardando normalização de quantidade. */
  itens_aguardando_quantidade?: number;
  produtos: ResumoProduto[];
}

export interface ItemContagem {
  item_id: number;
  nota_id: number;
  chave_acesso: string;
  numero_nota: string | null;
  numero_item: number | null;
  data_emissao: string | null;
  emitente_cnpj: string | null;
  emitente_nome: string | null;
  tipo: string | null;
  cfop: string | null;
  descricao_original: string;
  unidade: string | null;
  quantidade: string | null;
  quantidade_convertida: string | null;
  unidade_final: string | null;
  fator: string | null;
  fator_kg: string | null;
  papel: string | null;
  situacao: SituacaoContagem | null;
  motivo_codigo: string | null;
  motivo: string | null;
  quantidade_descontada: string | null;
  compra_chave: string | null;
  compra_numero_item: number | null;
  produto_normalizado: string | null;
  marca: string | null;
  marca_origem: string | null;
  marca_evidencia: string | null;
  alertas: string;
  situacao_nota: string | null;
}

export interface ListaItensContagem {
  cliente_caso_id: number | null;
  calculado: boolean;
  calculado_em: string | null;
  itens: ItemContagem[];
  total: number;
}

export interface CfopSemCategoria {
  cfop: string | null;
  itens: number;
  exemplo_descricao: string | null;
  exemplo_chave: string | null;
}

export interface ForaPorMotivo {
  motivo_codigo: string;
  rotulo: string;
  itens: number;
}

export interface DisparoRecalculo {
  status: string;
  task_id: string;
}

// Mesmos tetos do backend (LIMITE_IDS_EXPORTACAO em app/api/routes_contagem.py).
export const LIMITE_IDS_EXPORTACAO = 5000;

function montarQuery(filtros: FiltrosContagem, extras: Record<string, string> = {}): string {
  const query = new URLSearchParams();
  if (filtros.clienteCasoId !== undefined) query.set("cliente_caso_id", String(filtros.clienteCasoId));
  if (filtros.cnpj) query.set("cnpj", filtros.cnpj);
  if (filtros.dataInicio) query.set("data_inicio", filtros.dataInicio);
  if (filtros.dataFim) query.set("data_fim", filtros.dataFim);
  if (filtros.produtoCanonicoId !== undefined) query.set("produto_canonico_id", String(filtros.produtoCanonicoId));
  if (filtros.sentido) query.set("sentido", filtros.sentido);
  if (filtros.situacao) query.set("situacao", filtros.situacao);
  if (filtros.comAlerta) query.set("com_alerta", "true");
  for (const [chave, valor] of Object.entries(extras)) query.set(chave, valor);
  return query.toString();
}

/** O resumo não aceita sentido/situação (o backend só filtra caso, CNPJ, período e produto). */
export function resumoContagem(
  filtros: Pick<FiltrosContagem, "clienteCasoId" | "cnpj" | "dataInicio" | "dataFim" | "produtoCanonicoId">
): Promise<ResumoContagem> {
  return get<ResumoContagem>(`/api/contagem/resumo?${montarQuery(filtros)}`);
}

export function listarItensContagem(
  filtros: FiltrosContagem,
  paginacao: { limit?: number; offset?: number } = {}
): Promise<ListaItensContagem> {
  const extras = { limit: String(paginacao.limit ?? 50), offset: String(paginacao.offset ?? 0) };
  return get<ListaItensContagem>(`/api/contagem/itens?${montarQuery(filtros, extras)}`);
}

/** Baixa o arquivo (CSV com BOM ou XLSX) dos itens que batem com os filtros. */
export function exportarItensContagem(filtros: FiltrosContagem, formato: FormatoExportacao): Promise<number> {
  return baixarArquivoGet(
    `/api/contagem/itens/exportar?${montarQuery(filtros, { formato })}`,
    `itens_contagem.${formato}`
  );
}

/** Baixa o arquivo só com os itens indicados (as fontes de uma resposta da Consulta). Até 5000 ids. */
export function exportarItensPorIds(itemIds: number[], formato: FormatoExportacao): Promise<number> {
  return baixarArquivoPost(
    "/api/contagem/itens/exportar-ids",
    { item_ids: itemIds, formato },
    `itens_contagem_selecao.${formato}`
  );
}

export function recalcularContagem(clienteCasoId: number): Promise<DisparoRecalculo> {
  return post<DisparoRecalculo>(`/api/contagem/recalcular?cliente_caso_id=${clienteCasoId}`);
}

/** CFOPs sem categoria na tabela, com contagem de itens e um exemplo. Só lista: a decisão é do escritório. */
export function listarCfopsSemCategoria(clienteCasoId: number): Promise<CfopSemCategoria[]> {
  return get<CfopSemCategoria[]>(`/api/contagem/cfops-sem-categoria?cliente_caso_id=${clienteCasoId}`);
}

/** Itens fora da conta do caso inteiro, agrupados pelo código do motivo. */
export function listarForaPorMotivo(clienteCasoId: number): Promise<ForaPorMotivo[]> {
  return get<ForaPorMotivo[]>(`/api/contagem/fora-por-motivo?cliente_caso_id=${clienteCasoId}`);
}
