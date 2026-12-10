import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { baixarRelatorioLote, listarLotesComErro, progressoLote } from "../../api/notas";
import { ErroApi } from "../../api/cliente";
import type { StatusNota } from "../../api/tipos";
import { Badge, type StatusBadge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { Card } from "../../componentes/Card";
import { Paginacao } from "../../componentes/Paginacao";
import { useToast } from "../../componentes/Toast";
import estilos from "./LotesComErro.module.css";

const LIMITE = 20;

const BADGE_POR_STATUS: Record<StatusNota, StatusBadge> = {
  sucesso: "sucesso",
  pendente: "pendente",
  processando: "processando",
  erro: "erro",
  duplicado: "neutro",
  evento: "evento",
};

const ROTULO_STATUS: Record<string, string> = {
  sucesso: "processada(s)",
  erro: "com erro",
  duplicado: "duplicada(s)",
  evento: "evento(s)",
  pendente: "pendente(s)",
  processando: "processando",
};

const FILTROS_STATUS: { valor: StatusNota | "todos"; rotulo: string }[] = [
  { valor: "todos", rotulo: "Todos" },
  { valor: "sucesso", rotulo: "Processadas" },
  { valor: "erro", rotulo: "Erros" },
  { valor: "duplicado", rotulo: "Duplicadas" },
  { valor: "evento", rotulo: "Eventos" },
  { valor: "pendente", rotulo: "Pendentes" },
  { valor: "processando", rotulo: "Processando" },
];

export function LotesComErro() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const { notificar } = useToast();
  const [offset, setOffset] = useState(0);
  const [loteExpandidoId, setLoteExpandidoId] = useState<string | null>(null);
  const [filtroStatus, setFiltroStatus] = useState<StatusNota | "todos">("todos");
  const [baixandoRelatorio, setBaixandoRelatorio] = useState(false);

  const lotes = useQuery({
    queryKey: ["lotes-relatorio", casoIdNumero, offset],
    queryFn: () => listarLotesComErro({ clienteCasoId: casoIdNumero, limit: LIMITE, offset, todos: true }),
  });

  const detalheLoteExpandido = useQuery({
    queryKey: ["progresso-lote", loteExpandidoId],
    queryFn: () => progressoLote(loteExpandidoId as string),
    enabled: loteExpandidoId !== null,
  });

  function alternarExpandido(loteId: string) {
    setLoteExpandidoId((atual) => (atual === loteId ? null : loteId));
    setFiltroStatus("todos");
  }

  async function handleBaixarRelatorio(loteId: string) {
    setBaixandoRelatorio(true);
    try {
      await baixarRelatorioLote(loteId);
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setBaixandoRelatorio(false);
    }
  }

  const todosArquivos = detalheLoteExpandido.data?.arquivos ?? [];
  const arquivosFiltrados =
    filtroStatus === "todos" ? todosArquivos : todosArquivos.filter((arquivo) => arquivo.status === filtroStatus);

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Relatório de lotes</h1>
        <p className={estilos.subtitulo}>
          Todos os lotes enviados, com o resumo de status dos arquivos. Ao abrir um lote, você vê cada arquivo, com
          status e motivo.
        </p>
      </div>

      <Card>
        <div className={estilos.tabela}>
          <div className={estilos.cabecalhoTabela}>
            <span>DATA/HORA</span>
            <span>LOTE</span>
            <span>USUÁRIO</span>
            <span>ARQUIVOS / STATUS</span>
            <span />
          </div>

          {lotes.data?.itens.length === 0 && (
            <p className={estilos.vazio}>Nenhum lote encontrado.</p>
          )}

          {lotes.data?.itens.map((lote) => {
            const expandido = loteExpandidoId === lote.id;
            return (
              <div key={lote.id} className={estilos.grupoLinha}>
                <div className={estilos.linha}>
                  <span>{new Date(lote.criado_em).toLocaleString("pt-BR")}</span>
                  <span className={estilos.codigoLote}>#{lote.id.slice(0, 8)}</span>
                  <span>{lote.usuario_nome ?? "—"}</span>
                  <span className={estilos.resumoStatus}>
                    <span>
                      {lote.arquivos_com_erro} com erro de {lote.total_arquivos}
                    </span>
                    {Object.entries(lote.por_status ?? {}).map(([status, quantidade]) => (
                      <span key={status} className={estilos.itemResumoStatus}>
                        {quantidade} {ROTULO_STATUS[status] ?? status}
                      </span>
                    ))}
                  </span>
                  <Botao type="button" variante="secundario" onClick={() => alternarExpandido(lote.id)}>
                    {expandido ? "Ocultar arquivos" : "Ver relatório do lote"}
                  </Botao>
                </div>

                {expandido && (
                  <div className={estilos.subTabela}>
                    <div className={estilos.barraSubTabela}>
                      <div className={estilos.filtrosStatus}>
                        {FILTROS_STATUS.map((filtro) => (
                          <button
                            key={filtro.valor}
                            type="button"
                            className={`${estilos.filtroStatus} ${filtroStatus === filtro.valor ? estilos.filtroStatusAtivo : ""}`}
                            onClick={() => setFiltroStatus(filtro.valor)}
                          >
                            {filtro.rotulo}
                          </button>
                        ))}
                      </div>
                      <Botao
                        type="button"
                        variante="secundario"
                        disabled={baixandoRelatorio}
                        onClick={() => handleBaixarRelatorio(lote.id)}
                      >
                        {baixandoRelatorio ? "Baixando..." : "Baixar relatório (CSV)"}
                      </Botao>
                    </div>
                    <div className={estilos.cabecalhoSubTabela}>
                      <span>ARQUIVO</span>
                      <span>STATUS</span>
                      <span>MOTIVO</span>
                      <span>NOTA</span>
                    </div>
                    {detalheLoteExpandido.isLoading && <p className={estilos.vazio}>Carregando arquivos...</p>}
                    {!detalheLoteExpandido.isLoading && arquivosFiltrados.length === 0 && (
                      <p className={estilos.vazio}>Nenhum arquivo com esse status.</p>
                    )}
                    {!detalheLoteExpandido.isLoading &&
                      arquivosFiltrados.map((arquivo) => (
                        <div key={arquivo.id} className={estilos.linhaSubTabela}>
                          <span className={estilos.nomeArquivo} title={arquivo.nome_arquivo}>
                            {arquivo.nome_arquivo}
                          </span>
                          <span>{arquivo.status ? <Badge status={BADGE_POR_STATUS[arquivo.status]} /> : "-"}</span>
                          <span className={estilos.motivoErro}>{arquivo.motivo_erro ?? "-"}</span>
                          <span>
                            {arquivo.nota_id !== null ? (
                              <Link className={estilos.linkNota} to={`/casos/${casoId}/notas/${arquivo.nota_id}`}>
                                Ver nota
                              </Link>
                            ) : (
                              "-"
                            )}
                          </span>
                        </div>
                      ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {lotes.data && <Paginacao offset={offset} limite={LIMITE} total={lotes.data.total} onMudar={setOffset} />}
      </Card>
    </div>
  );
}
