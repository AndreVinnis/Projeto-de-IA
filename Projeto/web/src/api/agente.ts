import { ErroApi, get, postJson } from "./cliente";
import type {
  ListaRegrasVocabulario,
  MetricasAgente,
  PreviaRegraVocabulario,
  RegraVocabulario,
  StatusRegraVocabulario,
} from "./tipos";

interface ParametrosListarVocabulario {
  clienteCasoId: number;
  status?: StatusRegraVocabulario;
  limit?: number; // máximo 200 no backend
  offset?: number;
}

export function listarVocabulario(params: ParametrosListarVocabulario): Promise<ListaRegrasVocabulario> {
  const query = new URLSearchParams({ cliente_caso_id: String(params.clienteCasoId) });
  if (params.status) query.set("status", params.status);
  query.set("limit", String(params.limit ?? 20));
  query.set("offset", String(params.offset ?? 0));
  return get<ListaRegrasVocabulario>(`/api/agente/vocabulario?${query.toString()}`);
}

/** Regra criada à mão (administrador): nasce `proposta` e segue o caminho de prévia e ativação. */
export function criarRegraVocabulario(
  clienteCasoId: number,
  termoOrigem: string,
  termoDestino: string,
  substituiRegraId?: number
): Promise<RegraVocabulario> {
  return postJson<RegraVocabulario>("/api/agente/vocabulario", {
    cliente_caso_id: clienteCasoId,
    termo_origem: termoOrigem,
    termo_destino: termoDestino,
    ...(substituiRegraId !== undefined ? { substitui_regra_id: substituiRegraId } : {}),
  });
}

/** Só para regra `proposta`. Grava e devolve a prévia. */
export function gerarPreviaRegra(regraId: number): Promise<PreviaRegraVocabulario> {
  return postJson<PreviaRegraVocabulario>(`/api/agente/vocabulario/${regraId}/previa`, {});
}

/** Com conflito a API responde 409 e `ErroApi.detalhe` leva `{mensagem, previa}` (ver `previaDoConflito`). */
export function ativarRegra(regraId: number): Promise<RegraVocabulario> {
  return postJson<RegraVocabulario>(`/api/agente/vocabulario/${regraId}/ativar`, {});
}

export function rejeitarRegra(regraId: number, motivo: string): Promise<RegraVocabulario> {
  return postJson<RegraVocabulario>(`/api/agente/vocabulario/${regraId}/rejeitar`, { motivo });
}

/** Só para regra `ativa`. */
export function desativarRegra(regraId: number): Promise<RegraVocabulario> {
  return postJson<RegraVocabulario>(`/api/agente/vocabulario/${regraId}/desativar`, {});
}

export function obterMetricasAgente(clienteCasoId: number): Promise<MetricasAgente> {
  return get<MetricasAgente>(`/api/agente/metricas?cliente_caso_id=${clienteCasoId}`);
}

/** A prévia que acompanha o 409 de "ativar com conflito", ou null para qualquer outro erro. */
export function previaDoConflito(erro: unknown): PreviaRegraVocabulario | null {
  if (!(erro instanceof ErroApi) || erro.status !== 409) return null;
  const detalhe = erro.detalhe;
  if (!detalhe || typeof detalhe !== "object" || !("previa" in detalhe)) return null;
  const previa = (detalhe as { previa: unknown }).previa;
  if (!previa || typeof previa !== "object") return null;
  const { itens_tocados, conflitos, pendentes_resolvidos, itens_em_conflito } = previa as Partial<PreviaRegraVocabulario>;
  if (typeof conflitos !== "number") return null;
  return {
    itens_tocados: itens_tocados ?? 0,
    conflitos,
    pendentes_resolvidos: pendentes_resolvidos ?? 0,
    itens_em_conflito: Array.isArray(itens_em_conflito) ? itens_em_conflito : [],
  };
}
