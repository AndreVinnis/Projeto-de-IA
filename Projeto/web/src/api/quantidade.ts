import { get, postJson } from "./cliente";

// Contratos de app/api/routes_quantidade.py (rotas sob /api/contagem).
// Decimais chegam como string e nunca viram number em cálculo: formatar só na
// exibição (utilitarios/formatarDecimal.ts).

export type ConfiancaSugestao = "media" | "baixa";
export type EscopoRegra = "item" | "produto_unidade" | "caso_unidade";
export type ContadorModo = "qualquer" | "sem" | "exato";
export type OrigemPeso = "descricao" | "fixo" | "nenhum";
export type UnidadeAlvo = "KG" | "PCT" | "UN" | "CX";

export const UNIDADES_ALVO: UnidadeAlvo[] = ["KG", "PCT", "UN", "CX"];

export interface AssinaturaGrupo {
  familia_unidade: string | null;
  contador: number | null;
  peso_lido_kg: string | null;
  produto_canonico_id: number | null;
}

export interface SugestaoGrupo {
  fator: string | null;
  unidade: string | null;
  confianca: ConfiancaSugestao | null;
  evidencia: string | null;
}

export interface GrupoQuantidade {
  assinatura: AssinaturaGrupo;
  produto_canonico_id: number | null;
  produto: string | null;
  unidade_contagem: string;
  unidades: string[];
  itens: number;
  notas: number;
  impacto_valor: string;
  impacto_kg: string | null;
  exemplos: string[];
  sugestao: SugestaoGrupo | null;
  sugestao_mista: boolean;
  motivos_conversao: string[];
  motivos: string[];
}

export interface ListaGrupos {
  cliente_caso_id: number;
  total: number;
  total_itens: number;
  grupos: GrupoQuantidade[];
}

export interface ItemDoGrupo {
  item_id: number;
  nota_id: number;
  numero_nota: string | null;
  chave_acesso: string | null;
  data_emissao: string | null;
  descricao_original: string | null;
  unidade: string | null;
  quantidade: string | null;
  valor_total: string | null;
  motivo_codigo: string | null;
  motivo_conversao: string | null;
  fator_sugerido: string | null;
  unidade_sugerida: string | null;
  confianca_sugestao: string | null;
  evidencia_sugestao: string | null;
  peso_lido_kg: string | null;
}

export interface ListaItensDoGrupo {
  cliente_caso_id: number;
  assinatura: AssinaturaGrupo;
  total: number;
  itens: ItemDoGrupo[];
}

export interface CamposRegra {
  escopo: EscopoRegra;
  item_nota_id: number | null;
  produto_canonico_id: number | null;
  familia_unidade: string | null;
  contador: number | null;
  contador_modo: ContadorModo;
  origem_peso: OrigemPeso;
  peso_kg_fixo: string | null;
  unidades_por_embalagem: string | null;
  usar_contador: boolean;
  unidade_alvo: UnidadeAlvo;
  observacao: string | null;
}

export interface RegraConversao extends CamposRegra {
  id: number;
  cliente_caso_id: number;
  item_descricao: string | null;
  produto: string | null;
  ativa: boolean;
  substitui_regra_id: number | null;
  criado_por_id: number | null;
  criado_por_nome: string | null;
  criado_em: string | null;
  desativada_por_id: number | null;
  desativada_por_nome: string | null;
  desativada_em: string | null;
}

export interface ListaRegras {
  cliente_caso_id: number;
  total: number;
  itens: RegraConversao[];
}

export interface EstadoPrevia {
  situacao: string | null;
  motivo_codigo: string | null;
  quantidade: string | null;
  unidade_final: string | null;
  fator?: string | null;
  fator_descricao?: string | null;
  regra_conversao_id?: number | null;
  aplicada_a_regra_da_previa?: boolean;
}

export interface ItemPrevia {
  item_id: number;
  nota_id: number;
  numero_nota: string | null;
  descricao_original: string | null;
  unidade: string | null;
  quantidade: string | null;
  de: EstadoPrevia;
  para: EstadoPrevia;
}

export interface TotaisPrevia {
  entradas_brutas: string;
  devolucoes_compra: string;
  vendas: string;
  liquido: string;
}

export interface TotalPreviaProduto {
  produto_canonico_id: number | null;
  produto: string | null;
  unidade: string;
  antes: TotaisPrevia;
  depois: TotaisPrevia;
}

export interface PreviaRegra {
  cliente_caso_id: number;
  /** Recálculo pendente/em andamento ou última falha: a comparação usa a contagem gravada. */
  aviso: string | null;
  itens_alterados: number;
  itens_com_a_regra: number;
  itens_sem_calculo: number;
  resumo: { entram_na_conta: number; saem_da_conta: number; mudam_quantidade: number };
  amostra: ItemPrevia[];
  totais: TotalPreviaProduto[];
}

export interface RegraCriadaEmLote {
  regra: RegraConversao;
  assinatura: AssinaturaGrupo;
  itens: number;
}

export interface GrupoIgnorado {
  assinatura: AssinaturaGrupo;
  motivo: string;
}

export interface ResultadoLote {
  cliente_caso_id: number;
  criadas: RegraCriadaEmLote[];
  ignoradas: GrupoIgnorado[];
  itens_confirmados: number;
}

export interface FiltrosFila {
  clienteCasoId: number;
  confianca?: ConfiancaSugestao;
  produtoCanonicoId?: number;
}

const BASE = "/api/contagem";

function queryFila(filtros: FiltrosFila, extras: Record<string, string> = {}): string {
  const query = new URLSearchParams({ cliente_caso_id: String(filtros.clienteCasoId) });
  if (filtros.confianca) query.set("confianca", filtros.confianca);
  if (filtros.produtoCanonicoId !== undefined) query.set("produto_canonico_id", String(filtros.produtoCanonicoId));
  for (const [chave, valor] of Object.entries(extras)) query.set(chave, valor);
  return query.toString();
}

export function listarGruposQuantidade(
  filtros: FiltrosFila,
  paginacao: { limit: number; offset: number }
): Promise<ListaGrupos> {
  return get<ListaGrupos>(
    `${BASE}/quantidade/pendentes?${queryFila(filtros, { limit: String(paginacao.limit), offset: String(paginacao.offset) })}`
  );
}

export function listarItensDoGrupo(
  clienteCasoId: number,
  assinatura: AssinaturaGrupo,
  paginacao: { limit: number; offset: number }
): Promise<ListaItensDoGrupo> {
  const query = new URLSearchParams({
    cliente_caso_id: String(clienteCasoId),
    limit: String(paginacao.limit),
    offset: String(paginacao.offset),
  });
  // Parâmetro omitido = null no backend (grupo sem unidade, contador, peso ou produto).
  if (assinatura.familia_unidade !== null) query.set("familia_unidade", assinatura.familia_unidade);
  if (assinatura.contador !== null) query.set("contador", String(assinatura.contador));
  if (assinatura.peso_lido_kg !== null) query.set("peso_lido_kg", assinatura.peso_lido_kg);
  if (assinatura.produto_canonico_id !== null) query.set("produto_canonico_id", String(assinatura.produto_canonico_id));
  return get<ListaItensDoGrupo>(`${BASE}/quantidade/grupo/itens?${query.toString()}`);
}

export interface EstadoRecalculo {
  cliente_caso_id: number;
  /** Trava tomada ou marca "sujo". Recálculo só enfileirado ainda não aparece aqui. */
  recalculando: boolean;
  /** Horário do último cálculo gravado do caso (ISO), ou null. */
  calculado_em: string | null;
  ultima_falha: { texto: string; em: string } | null;
}

export function obterEstadoRecalculo(clienteCasoId: number): Promise<EstadoRecalculo> {
  return get<EstadoRecalculo>(`${BASE}/quantidade/estado-recalculo?cliente_caso_id=${clienteCasoId}`);
}

export function listarRegras(clienteCasoId: number): Promise<ListaRegras> {
  return get<ListaRegras>(`${BASE}/regras?cliente_caso_id=${clienteCasoId}&limit=500`);
}

/**
 * Prévia de uma regra. Ao ALTERAR, `substituiRegraId` tira a regra antiga das
 * ativas no cálculo (ela será desativada ao gravar).
 */
export function preverRegra(
  clienteCasoId: number,
  campos: CamposRegra,
  substituiRegraId?: number
): Promise<PreviaRegra> {
  return postJson<PreviaRegra>(`${BASE}/regras/previa?limite_amostra=50`, {
    cliente_caso_id: clienteCasoId,
    ...campos,
    ...(substituiRegraId !== undefined ? { substitui_regra_id: substituiRegraId } : {}),
  });
}

export function criarRegra(clienteCasoId: number, campos: CamposRegra): Promise<RegraConversao> {
  return postJson<RegraConversao>(`${BASE}/regras`, { cliente_caso_id: clienteCasoId, ...campos });
}

export function alterarRegra(regraId: number, campos: CamposRegra): Promise<RegraConversao> {
  return postJson<RegraConversao>(`${BASE}/regras/${regraId}/alterar`, campos);
}

export function desativarRegra(regraId: number): Promise<RegraConversao> {
  return postJson<RegraConversao>(`${BASE}/regras/${regraId}/desativar`, {});
}

export function confirmarLote(clienteCasoId: number, grupos: AssinaturaGrupo[]): Promise<ResultadoLote> {
  return postJson<ResultadoLote>(`${BASE}/quantidade/confirmar-lote`, { cliente_caso_id: clienteCasoId, grupos });
}
