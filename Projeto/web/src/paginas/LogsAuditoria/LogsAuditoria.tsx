import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listarAprovacoesFiltro, listarLogsAuditoria } from "../../api/auditoria";
import { obterExecucao, repetirExecucao } from "../../api/reprocessamentos";
import type { AprovacaoFiltro, ExecucaoReprocessamento, LogAuditoria, ResultadoReprocessamento } from "../../api/tipos";
import { useAuth } from "../../auth/ContextoAuth";
import { ehSuperadministrador } from "../../auth/papeis";
import { Botao } from "../../componentes/Botao";
import { Card } from "../../componentes/Card";
import { Modal } from "../../componentes/Modal";
import { Paginacao } from "../../componentes/Paginacao";
import { Tabela, type ColunaTabela } from "../../componentes/Tabela";
import estilos from "./LogsAuditoria.module.css";

const LIMITE = 20;
const MAX_PROBLEMAS_EXIBIDOS = 5;

const ROTULO_STATUS: Record<ExecucaoReprocessamento["status"], string> = {
  na_fila: "Na fila",
  em_andamento: "Em andamento",
  concluido: "Concluído",
  falhou: "Falhou",
};

function formatarDuracao(segundos: number): string {
  const total = Math.round(segundos);
  if (total < 60) return `${total}s`;
  const minutos = Math.floor(total / 60);
  const resto = total % 60;
  if (minutos < 60) return `${minutos}min${String(resto).padStart(2, "0")}s`;
  return `${Math.floor(minutos / 60)}h${String(minutos % 60).padStart(2, "0")}min`;
}

function lerResumoJson(log: LogAuditoria): Record<string, unknown> | null {
  if (log.resumo == null) return null;
  let resultado: unknown;
  try {
    resultado = JSON.parse(log.resumo);
  } catch {
    return null;
  }
  if (typeof resultado !== "object" || resultado === null || Array.isArray(resultado)) return null;
  return resultado as Record<string, unknown>;
}

function formatarPercentual(valor: unknown): string | null {
  const numero = typeof valor === "number" ? valor : typeof valor === "string" ? Number(valor) : NaN;
  return Number.isFinite(numero) ? `${(numero * 100).toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%` : null;
}

/** Resumo do log "normalizacao_filtro": nomes digitados, limite e totais. */
function formatarResumoFiltro(dados: Record<string, unknown>): string {
  const partes: string[] = [];
  if (Array.isArray(dados.nomes)) partes.push(`Nomes: ${dados.nomes.map(String).join(", ")}`);
  const limite = formatarPercentual(dados.limiar);
  if (limite) partes.push(`Limite: ${limite}`);
  const contagem = (rotulo: string, valor: unknown) => {
    if (typeof valor === "number" && Number.isFinite(valor)) partes.push(`${rotulo}: ${valor.toLocaleString("pt-BR")}`);
  };
  contagem("Itens pendentes", dados.itens_pendentes);
  contagem("Itens aprovados", dados.itens_aprovados_filtro);
  contagem("Itens retidos", dados.itens_retidos_filtro);
  return partes.join(" · ");
}

function formatarResumo(log: LogAuditoria): string | null {
  if (log.acao === "normalizacao_filtro") {
    const dados = lerResumoJson(log);
    return dados ? formatarResumoFiltro(dados) || log.resumo : log.resumo;
  }
  if (log.acao !== "normalizacao_execucao" || log.resumo == null) return log.resumo;

  const dados = lerResumoJson(log);
  if (dados === null) return log.resumo;
  const partes: string[] = [];
  const rotulosStatus: Record<string, string> = {
    ok: "Concluído",
    falha_lote: "Falha em lote",
    falha_filtro: "Falha no filtro por nome",
    erro_inesperado: "Erro inesperado",
    interrompida: "Interrompida",
  };
  if (typeof dados.status === "string" && dados.status) {
    partes.push(`Status: ${Object.prototype.hasOwnProperty.call(rotulosStatus, dados.status) ? rotulosStatus[dados.status] : dados.status}`);
  }

  const adicionarContagem = (rotulo: string, valor: unknown) => {
    if (typeof valor === "number" && Number.isFinite(valor) && valor >= 0) {
      partes.push(`${rotulo}: ${valor.toLocaleString("pt-BR")}`);
    }
  };
  adicionarContagem("Descrições únicas", dados.descricoes_unicas);
  adicionarContagem("Aprovados no filtro por nome", dados.itens_aprovados_filtro);
  adicionarContagem("Retidos no filtro por nome", dados.itens_retidos_filtro);

  if (typeof dados.consumo === "object" && dados.consumo !== null && !Array.isArray(dados.consumo)) {
    const consumo = dados.consumo as Record<string, unknown>;
    adicionarContagem("Descrições enviadas à IA", consumo.descricoes_enviadas_ia);
    adicionarContagem("Tokens de entrada", consumo.tokens_entrada);
    adicionarContagem("Tokens de cache (criação)", consumo.tokens_cache_criacao);
    adicionarContagem("Tokens de cache (leitura)", consumo.tokens_cache_leitura);
    adicionarContagem("Tokens de saída", consumo.tokens_saida);
    adicionarContagem("Chamadas de embedding (consulta)", consumo.chamadas_embedding_consulta);
    adicionarContagem("Chamadas de embedding (documento)", consumo.chamadas_embedding_documento);
  }

  if (typeof dados.duracao_segundos === "number" && Number.isFinite(dados.duracao_segundos) && dados.duracao_segundos >= 0) {
    partes.push(`Duração: ${formatarDuracao(dados.duracao_segundos)}`);
  }
  return partes.length > 0 ? partes.join(" · ") : log.resumo;
}

function formatarPeriodo(execucao: ExecucaoReprocessamento): string {
  if (!execucao.iniciado_em) return "—";
  const inicio = new Date(execucao.iniciado_em).toLocaleString("pt-BR");
  if (!execucao.terminado_em) return `${inicio} → em andamento`;
  const fim = new Date(execucao.terminado_em).toLocaleString("pt-BR");
  const duracao = execucao.duracao_segundos != null ? ` (${formatarDuracao(execucao.duracao_segundos)})` : "";
  return `${inicio} → ${fim}${duracao}`;
}

function plural(n: number, singular: string, pluralTexto: string): string {
  return `${n} ${n === 1 ? singular : pluralTexto}`;
}

/** Resumo legível das contagens do JSON de resultado (sem despejar o objeto cru). */
function resumirResultado(resultado: ResultadoReprocessamento): string[] {
  const linhas: string[] = [];
  const numero = (valor: unknown): number | null => (typeof valor === "number" ? valor : null);
  const notas = numero(resultado.notas_processadas);
  if (notas !== null) linhas.push(`${plural(notas, "nota processada", "notas processadas")}`);
  const comProblema = numero(resultado.notas_com_problema);
  if (comProblema !== null) linhas.push(`${plural(comProblema, "nota com problema", "notas com problema")}`);
  const eventos = numero(resultado.eventos_atualizados);
  if (eventos !== null) linhas.push(`${plural(eventos, "evento atualizado", "eventos atualizados")}`);
  const duplicados = numero(resultado.eventos_duplicados);
  if (duplicados) linhas.push(`${plural(duplicados, "evento duplicado", "eventos duplicados")}`);
  const eventosDoc = numero(resultado.eventos_documento_atualizados);
  if (eventosDoc) linhas.push(`${plural(eventosDoc, "evento com documento atualizado", "eventos com documento atualizado")}`);
  const cancelamentos = numero(resultado.cancelamentos_retroativos);
  if (cancelamentos !== null) linhas.push(`${plural(cancelamentos, "cancelamento retroativo", "cancelamentos retroativos")}`);
  const casos = numero(resultado.casos_recalculados);
  if (casos !== null) linhas.push(`${plural(casos, "caso recalculado", "casos recalculados")}`);
  return linhas;
}

function descreverProblema(problema: unknown): string {
  if (Array.isArray(problema)) return problema.map((parte) => String(parte)).join(" · ");
  return typeof problema === "string" ? problema : JSON.stringify(problema);
}

function DetalheReprocessamento({ log, onFechar }: { log: LogAuditoria; onFechar: () => void }) {
  const reprocessamentoId = log.reprocessamento_id as number;
  const { usuario } = useAuth();
  const queryClient = useQueryClient();
  const [confirmando, setConfirmando] = useState(false);
  const [iniciado, setIniciado] = useState(false);

  const execucao = useQuery({
    queryKey: ["reprocessamento", reprocessamentoId],
    queryFn: () => obterExecucao(reprocessamentoId),
  });

  const repetir = useMutation({
    mutationFn: () => repetirExecucao(reprocessamentoId),
    onSuccess: () => {
      setConfirmando(false);
      setIniciado(true);
      void queryClient.invalidateQueries({ queryKey: ["logs-auditoria"] });
      void queryClient.invalidateQueries({ queryKey: ["reprocessamento", reprocessamentoId] });
    },
    onError: () => setConfirmando(false),
  });

  const dados = execucao.data;
  const ehSuper = ehSuperadministrador(usuario?.role);
  const resumo = dados?.resultado ? resumirResultado(dados.resultado) : [];
  const problemas = dados?.resultado?.problemas ?? [];
  const totalProblemas =
    typeof dados?.resultado?.notas_com_problema === "number" ? dados.resultado.notas_com_problema : problemas.length;

  return (
    <div className={estilos.detalheModal}>
      <div>
        <p className={estilos.rotuloDetalhe}>Ação</p>
        <p className={estilos.valorDetalhe}>{log.acao}</p>
      </div>

      {execucao.isLoading && <p className={estilos.valorDetalhe}>Carregando detalhes do reprocessamento...</p>}
      {execucao.isError && (
        <p className={estilos.mensagemErro}>
          {execucao.error instanceof Error ? execucao.error.message : "Não foi possível carregar a execução."}
        </p>
      )}

      {dados && (
        <>
          <div>
            <p className={estilos.rotuloDetalhe}>Reprocessamento</p>
            <p className={estilos.valorDetalhe}>
              {dados.nome}
              {dados.descricao ? ` · ${dados.descricao}` : ""}
            </p>
          </div>
          <div>
            <p className={estilos.rotuloDetalhe}>Disparado por</p>
            <p className={estilos.valorDetalhe}>{dados.disparado_por}</p>
          </div>
          <div>
            <p className={estilos.rotuloDetalhe}>Escopo</p>
            <p className={estilos.valorDetalhe}>
              {dados.escopo === "todos" ? "Todos os casos" : (dados.cliente_caso_nome ?? "Caso excluído")}
            </p>
          </div>
          <div>
            <p className={estilos.rotuloDetalhe}>Início → fim</p>
            <p className={estilos.valorDetalhe}>{formatarPeriodo(dados)}</p>
          </div>
          <div>
            <p className={estilos.rotuloDetalhe}>Status</p>
            <p className={estilos.valorDetalhe}>{ROTULO_STATUS[dados.status] ?? dados.status}</p>
          </div>
          <div>
            <p className={estilos.rotuloDetalhe}>Resultado</p>
            <p className={estilos.valorDetalhe}>{resumo.length > 0 ? resumo.join(", ") : (log.resumo ?? "—")}</p>
            {problemas.length > 0 && (
              <ul className={estilos.listaProblemas}>
                {problemas.slice(0, MAX_PROBLEMAS_EXIBIDOS).map((problema, indice) => (
                  <li key={indice}>{descreverProblema(problema)}</li>
                ))}
                {totalProblemas > MAX_PROBLEMAS_EXIBIDOS && (
                  <li>e mais {totalProblemas - MAX_PROBLEMAS_EXIBIDOS}</li>
                )}
              </ul>
            )}
          </div>
          {dados.status === "falhou" && (
            <div>
              <p className={estilos.rotuloDetalhe}>Falha</p>
              <p className={estilos.erroFalha}>{dados.erro ?? "Sem detalhe do erro."}</p>
            </div>
          )}
        </>
      )}

      {iniciado && <p className={estilos.mensagemSucesso}>Reprocessamento iniciado, acompanhe pelos logs.</p>}
      {repetir.isError && (
        <p className={estilos.mensagemErro}>
          {repetir.error instanceof Error ? repetir.error.message : "Não foi possível repetir o reprocessamento."}
        </p>
      )}

      {confirmando && (
        <div className={estilos.confirmacao}>
          <p className={estilos.valorDetalhe}>Isso relê os XMLs e recalcula a contagem. Continuar?</p>
          <div className={estilos.acoesModal}>
            <Botao type="button" variante="secundario" onClick={() => setConfirmando(false)} disabled={repetir.isPending}>
              Cancelar
            </Botao>
            <Botao type="button" onClick={() => repetir.mutate()} disabled={repetir.isPending}>
              {repetir.isPending ? "Enviando..." : "Confirmar"}
            </Botao>
          </div>
        </div>
      )}

      <div className={estilos.acoesModal}>
        {ehSuper && dados && !confirmando && (
          <>
            <Botao
              type="button"
              disabled={dados.em_andamento || repetir.isPending}
              onClick={() => {
                setIniciado(false);
                repetir.reset();
                setConfirmando(true);
              }}
            >
              {dados.em_andamento ? "Já existe um reprocessamento em andamento" : "Repetir reprocessamento"}
            </Botao>
          </>
        )}
        <Botao type="button" variante="secundario" onClick={onFechar}>
          Fechar
        </Botao>
      </div>
    </div>
  );
}

const LIMITE_APROVACOES = 20;

function DetalheFiltro({ log, onFechar }: { log: LogAuditoria; onFechar: () => void }) {
  const [offset, setOffset] = useState(0);
  const dados = lerResumoJson(log);
  const aprovacoes = useQuery({
    queryKey: ["aprovacoes-filtro", log.id, offset],
    queryFn: () => listarAprovacoesFiltro(log.id, LIMITE_APROVACOES, offset),
  });

  const colunas: ColunaTabela<AprovacaoFiltro>[] = [
    { chave: "descricao_original", titulo: "Descrição do item", renderizar: (a) => a.descricao_original },
    { chave: "termo_correspondente", titulo: "Nome informado", renderizar: (a) => a.termo_correspondente },
    { chave: "similaridade", titulo: "Similaridade", renderizar: (a) => formatarPercentual(a.similaridade) ?? a.similaridade },
    { chave: "item_nota_id", titulo: "Item", renderizar: (a) => (a.item_nota_id != null ? `#${a.item_nota_id}` : "Excluído") },
  ];

  return (
    <div className={estilos.detalheModal}>
      <div>
        <p className={estilos.rotuloDetalhe}>Ação</p>
        <p className={estilos.valorDetalhe}>Filtro por nome antes da normalização</p>
      </div>
      <div>
        <p className={estilos.rotuloDetalhe}>Disparado por</p>
        <p className={estilos.valorDetalhe}>{log.usuario_nome}</p>
      </div>
      <div>
        <p className={estilos.rotuloDetalhe}>Resumo</p>
        <p className={estilos.valorDetalhe}>{dados ? formatarResumoFiltro(dados) : (log.resumo ?? "—")}</p>
      </div>
      <div>
        <p className={estilos.rotuloDetalhe}>Itens aprovados</p>
        {aprovacoes.isError ? (
          <p className={estilos.mensagemErro}>
            {aprovacoes.error instanceof Error ? aprovacoes.error.message : "Não foi possível carregar os itens aprovados."}
          </p>
        ) : (
          <>
            <Tabela
              colunas={colunas}
              linhas={aprovacoes.data?.itens ?? []}
              chaveLinha={(linha) => linha.id}
              vazio={aprovacoes.isLoading ? "Carregando..." : "Nenhum item aprovado nesta execução."}
            />
            {aprovacoes.data && (
              <Paginacao offset={offset} limite={LIMITE_APROVACOES} total={aprovacoes.data.total} onMudar={setOffset} />
            )}
          </>
        )}
      </div>
      <div className={estilos.acoesModal}>
        <Botao type="button" variante="secundario" onClick={onFechar}>
          Fechar
        </Botao>
      </div>
    </div>
  );
}

export function LogsAuditoria() {
  const [dataInicio, setDataInicio] = useState("");
  const [dataFim, setDataFim] = useState("");
  const [offset, setOffset] = useState(0);
  const [selecionado, setSelecionado] = useState<LogAuditoria | null>(null);

  const logs = useQuery({
    queryKey: ["logs-auditoria", dataInicio, dataFim, offset],
    queryFn: () =>
      listarLogsAuditoria({
        dataInicio: dataInicio || undefined,
        dataFim: dataFim || undefined,
        limit: LIMITE,
        offset,
      }),
  });

  const colunas: ColunaTabela<LogAuditoria>[] = [
    {
      chave: "criado_em",
      titulo: "Data/Hora",
      renderizar: (log) => new Date(log.criado_em).toLocaleString("pt-BR"),
    },
    { chave: "usuario_nome", titulo: "Usuário", renderizar: (log) => log.usuario_nome },
    { chave: "acao", titulo: "Ação", renderizar: (log) => log.acao },
    {
      chave: "resumo",
      titulo: "Resumo",
      renderizar: (log) => <span className={estilos.resumo}>{formatarResumo(log) ?? "-"}</span>,
    },
    {
      chave: "acoes",
      titulo: "",
      renderizar: (log) => (
        <button type="button" className={estilos.verDetalhes} onClick={() => setSelecionado(log)}>
          Ver detalhes
        </button>
      ),
    },
  ];

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Logs de Auditoria</h1>
        <p className={estilos.subtitulo}>Histórico de ações realizadas no sistema, da mais recente para a mais antiga</p>
      </div>

      <div className={estilos.barraFiltros}>
        <input
          type="date"
          className={estilos.campoData}
          aria-label="Data inicial"
          value={dataInicio}
          onChange={(evento) => {
            setDataInicio(evento.target.value);
            setOffset(0);
          }}
        />
        <input
          type="date"
          className={estilos.campoData}
          aria-label="Data final"
          value={dataFim}
          onChange={(evento) => {
            setDataFim(evento.target.value);
            setOffset(0);
          }}
        />
      </div>

      <Card>
        <Tabela
          colunas={colunas}
          linhas={logs.data?.itens ?? []}
          chaveLinha={(linha) => linha.id}
          vazio="Nenhum log encontrado para o período selecionado."
        />
        {logs.data && <Paginacao offset={offset} limite={LIMITE} total={logs.data.total} onMudar={setOffset} />}
      </Card>

      {selecionado && (
        <Modal
          aberto
          onFechar={() => setSelecionado(null)}
          titulo="Detalhes do log"
          tamanho={selecionado.acao === "normalizacao_filtro" ? "largo" : "padrao"}
        >
          {selecionado.reprocessamento_id != null ? (
            <DetalheReprocessamento log={selecionado} onFechar={() => setSelecionado(null)} />
          ) : selecionado.acao === "normalizacao_filtro" ? (
            <DetalheFiltro log={selecionado} onFechar={() => setSelecionado(null)} />
          ) : (
            <div className={estilos.detalheModal}>
              <div>
                <p className={estilos.rotuloDetalhe}>Ação</p>
                <p className={estilos.valorDetalhe}>{selecionado.acao}</p>
              </div>
              <div>
                <p className={estilos.rotuloDetalhe}>Pergunta do usuário</p>
                <p className={estilos.valorDetalhe}>{selecionado.pergunta_usuario ?? "—"}</p>
              </div>
              <div>
                <p className={estilos.rotuloDetalhe}>Resultado</p>
                <p className={estilos.valorDetalhe}>{formatarResumo(selecionado) ?? "—"}</p>
              </div>
              <div>
                <p className={estilos.rotuloDetalhe}>SQL gerado</p>
                <p className={estilos.valorDetalheCodigo}>{selecionado.sql_gerado ?? "—"}</p>
              </div>
              <div className={estilos.acoesModal}>
                <Botao type="button" variante="secundario" onClick={() => setSelecionado(null)}>
                  Fechar
                </Botao>
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}
