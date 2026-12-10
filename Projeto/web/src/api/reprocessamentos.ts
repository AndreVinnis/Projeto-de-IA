import { get, post } from "./cliente";
import type { ExecucaoReprocessamento } from "./tipos";

export function obterExecucao(id: number): Promise<ExecucaoReprocessamento> {
  return get<ExecucaoReprocessamento>(`/api/reprocessamentos/${id}`);
}

export function repetirExecucao(id: number): Promise<{ execucao_id: number }> {
  return post<{ execucao_id: number }>(`/api/reprocessamentos/${id}/repetir`);
}
