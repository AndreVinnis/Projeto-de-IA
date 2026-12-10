import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  exportarItensContagem,
  listarCfopsSemCategoria,
  listarForaPorMotivo,
  listarItensContagem,
  recalcularContagem,
  resumoContagem,
  type FiltrosContagem,
  type FormatoExportacao,
  type ItemContagem,
  type ResumoProduto,
  type SentidoContagem,
  type SituacaoContagem,
} from "../../api/contagem";
import { listarCanonicos } from "../../api/produtos";
import { ErroApi } from "../../api/cliente";
import { Botao } from "../../componentes/Botao";
import { Card } from "../../componentes/Card";
import { CampoTexto } from "../../componentes/CampoTexto";
import { Paginacao } from "../../componentes/Paginacao";
import { Select, type OpcaoSelect } from "../../componentes/Select";
import { useToast } from "../../componentes/Toast";
import { formatarDecimal } from "../../utilitarios/formatarDecimal";
import estilos from "./AuditoriaContagem.module.css";

const LIMITE_ITENS = 50;
const ESPERA_RECARGA_MS = 5000;
const TODOS = "todos";

const OPCOES_SENTIDO: OpcaoSelect<SentidoContagem | typeof TODOS>[] = [
  { valor: TODOS, rotulo: "Entrada e saída" },
  { valor: "entrada", rotulo: "Entrada" },
  { valor: "saida", rotulo: "Saída" },
];

const ROTULO_SITUACAO: Record<SituacaoContagem, string> = {
  entrou: "Entrou",
  devolucao_descontada: "Devolução descontada",
  saiu: "Saiu",
  fora: "Fora da conta",
};

const OPCOES_SITUACAO: OpcaoSelect<SituacaoContagem | typeof TODOS>[] = [
  { valor: TODOS, rotulo: "Todas as situações" },
  { valor: "entrou", rotulo: ROTULO_SITUACAO.entrou },
  { valor: "devolucao_descontada", rotulo: ROTULO_SITUACAO.devolucao_descontada },
  { valor: "saiu", rotulo: ROTULO_SITUACAO.saiu },
  { valor: "fora", rotulo: ROTULO_SITUACAO.fora },
];

interface FormularioFiltros {
  cnpj: string;
  dataInicio: string;
  dataFim: string;
  sentido: SentidoContagem | typeof TODOS;
  produto: string; // id do canônico ou "todos"
  situacao: SituacaoContagem | typeof TODOS;
  comAlerta: boolean;
}

const FILTROS_VAZIOS: FormularioFiltros = {
  cnpj: "",
  dataInicio: "",
  dataFim: "",
  sentido: TODOS,
  produto: TODOS,
  situacao: TODOS,
  comAlerta: false,
};

function chaveProduto(produto: ResumoProduto): string {
  return `${produto.produto_canonico_id ?? "sem"}|${produto.unidade ?? ""}`;
}

function formatarDataHora(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString("pt-BR") : "-";
}

function formatarData(iso: string | null): string {
  if (!iso) return "-";
  // A API manda a data de emissão como ISO; só a parte da data interessa na tela.
  const [ano, mes, dia] = iso.slice(0, 10).split("-");
  return ano && mes && dia ? `${dia}/${mes}/${ano}` : iso;
}

/** O que o item soma no total: a convertida se entrou, a descontada (negativa) se for devolução, nada se ficou fora. */
function quantidadeNaConta(item: ItemContagem): string {
  if (item.situacao === "entrou") return formatarDecimal(item.quantidade_convertida);
  if (item.situacao === "devolucao_descontada" && item.quantidade_descontada !== null) {
    return `−${formatarDecimal(item.quantidade_descontada)}`;
  }
  return "";
}

export function AuditoriaContagem() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const { notificar } = useToast();
  const queryClient = useQueryClient();

  const [formulario, setFormulario] = useState<FormularioFiltros>(FILTROS_VAZIOS);
  const [aplicados, setAplicados] = useState<FormularioFiltros>(FILTROS_VAZIOS);
  const [produtoDosItens, setProdutoDosItens] = useState<ResumoProduto | null>(null);
  const [expandidos, setExpandidos] = useState<Set<string>>(new Set());
  const [offset, setOffset] = useState(0);
  const [recalculando, setRecalculando] = useState(false);
  const [exportando, setExportando] = useState<FormatoExportacao | null>(null);
  const temporizador = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Trocar de caso pelo seletor da barra superior descarta filtros e seleção do caso anterior.
  useEffect(() => {
    setFormulario(FILTROS_VAZIOS);
    setAplicados(FILTROS_VAZIOS);
    setProdutoDosItens(null);
    setExpandidos(new Set());
    setOffset(0);
  }, [casoIdNumero]);

  useEffect(
    () => () => {
      if (temporizador.current) clearTimeout(temporizador.current);
    },
    []
  );

  const filtrosResumo: FiltrosContagem = {
    clienteCasoId: casoIdNumero,
    cnpj: aplicados.cnpj.trim() || undefined,
    dataInicio: aplicados.dataInicio || undefined,
    dataFim: aplicados.dataFim || undefined,
    produtoCanonicoId: aplicados.produto === TODOS ? undefined : Number(aplicados.produto),
  };

  // A tabela de itens usa todos os filtros; o produto clicado no resumo tem prioridade sobre o do formulário.
  const filtrosItens: FiltrosContagem = {
    ...filtrosResumo,
    produtoCanonicoId: produtoDosItens?.produto_canonico_id ?? filtrosResumo.produtoCanonicoId,
    sentido: aplicados.sentido === TODOS ? undefined : aplicados.sentido,
    situacao: aplicados.situacao === TODOS ? undefined : aplicados.situacao,
    comAlerta: aplicados.comAlerta || undefined,
  };

  const resumo = useQuery({
    queryKey: ["contagem-resumo", filtrosResumo],
    queryFn: () => resumoContagem(filtrosResumo),
    enabled: Number.isFinite(casoIdNumero),
  });

  const itens = useQuery({
    queryKey: ["contagem-itens", filtrosItens, offset],
    queryFn: () => listarItensContagem(filtrosItens, { limit: LIMITE_ITENS, offset }),
    enabled: Number.isFinite(casoIdNumero),
  });

  const cfopsSemCategoria = useQuery({
    queryKey: ["contagem-cfops-sem-categoria", casoIdNumero],
    queryFn: () => listarCfopsSemCategoria(casoIdNumero),
    enabled: Number.isFinite(casoIdNumero),
  });

  const foraPorMotivo = useQuery({
    queryKey: ["contagem-fora-por-motivo", casoIdNumero],
    queryFn: () => listarForaPorMotivo(casoIdNumero),
    enabled: Number.isFinite(casoIdNumero),
  });

  const canonicos = useQuery({
    queryKey: ["contagem-canonicos", casoIdNumero],
    queryFn: () => listarCanonicos({ clienteCasoId: casoIdNumero, limit: 200 }),
    enabled: Number.isFinite(casoIdNumero),
  });

  const opcoesProduto: OpcaoSelect<string>[] = [
    { valor: TODOS, rotulo: "Todos os produtos" },
    ...(canonicos.data?.itens.map((canonico) => ({ valor: String(canonico.id), rotulo: canonico.nome_canonico })) ?? []),
  ];
  const canonicosTruncados = (canonicos.data?.total ?? 0) > (canonicos.data?.itens.length ?? 0);

  function recarregar() {
    void queryClient.invalidateQueries({ queryKey: ["contagem-resumo"] });
    void queryClient.invalidateQueries({ queryKey: ["contagem-itens"] });
    void queryClient.invalidateQueries({ queryKey: ["contagem-cfops-sem-categoria"] });
    void queryClient.invalidateQueries({ queryKey: ["contagem-fora-por-motivo"] });
  }

  function handleAplicar(evento: FormEvent) {
    evento.preventDefault();
    setAplicados(formulario);
    setProdutoDosItens(null);
    setOffset(0);
  }

  function handleLimpar() {
    setFormulario(FILTROS_VAZIOS);
    setAplicados(FILTROS_VAZIOS);
    setProdutoDosItens(null);
    setOffset(0);
  }

  function alternarExpandido(chave: string) {
    setExpandidos((atual) => {
      const proximo = new Set(atual);
      if (proximo.has(chave)) proximo.delete(chave);
      else proximo.add(chave);
      return proximo;
    });
  }

  function selecionarProduto(produto: ResumoProduto) {
    if (produto.produto_canonico_id === null) return; // "Sem produto normalizado" não tem id para filtrar
    const mesmo = produtoDosItens !== null && chaveProduto(produtoDosItens) === chaveProduto(produto);
    setProdutoDosItens(mesmo ? null : produto);
    setOffset(0);
  }

  async function handleRecalcular() {
    setRecalculando(true);
    try {
      await recalcularContagem(casoIdNumero);
      notificar("Recálculo iniciado. O resumo será recarregado em instantes.", "sucesso");
      if (temporizador.current) clearTimeout(temporizador.current);
      temporizador.current = setTimeout(recarregar, ESPERA_RECARGA_MS);
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setRecalculando(false);
    }
  }

  async function handleExportar(formato: FormatoExportacao) {
    setExportando(formato);
    try {
      await exportarItensContagem(filtrosItens, formato);
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setExportando(null);
    }
  }

  const calculado = resumo.data?.calculado ?? itens.data?.calculado;
  const calculadoEm = resumo.data?.calculado_em ?? itens.data?.calculado_em ?? null;

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Auditoria de contagem</h1>
        <p className={estilos.subtitulo}>
          Quantidade de cada produto que entrou, foi devolvida e ficou líquida, com os itens de nota que compõem cada
          número. O caso é o selecionado na barra superior.
        </p>
      </div>

      <Card>
        <form className={estilos.filtros} onSubmit={handleAplicar}>
          <CampoTexto
            rotulo="CNPJ do cliente"
            name="cnpj"
            placeholder="00.000.000/0000-00"
            value={formulario.cnpj}
            onChange={(evento) => setFormulario({ ...formulario, cnpj: evento.target.value })}
          />
          <CampoTexto
            rotulo="Data início"
            name="data-inicio"
            type="date"
            value={formulario.dataInicio}
            onChange={(evento) => setFormulario({ ...formulario, dataInicio: evento.target.value })}
          />
          <CampoTexto
            rotulo="Data fim"
            name="data-fim"
            type="date"
            value={formulario.dataFim}
            onChange={(evento) => setFormulario({ ...formulario, dataFim: evento.target.value })}
          />
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Sentido (itens)</span>
            <Select
              valor={formulario.sentido}
              opcoes={OPCOES_SENTIDO}
              onMudar={(sentido) => setFormulario({ ...formulario, sentido })}
              rotuloAria="Sentido"
            />
          </div>
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Produto canônico</span>
            <Select
              valor={formulario.produto}
              opcoes={opcoesProduto}
              onMudar={(produto) => setFormulario({ ...formulario, produto })}
              rotuloAria="Produto canônico"
            />
          </div>
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Situação (itens)</span>
            <Select
              valor={formulario.situacao}
              opcoes={OPCOES_SITUACAO}
              onMudar={(situacao) => setFormulario({ ...formulario, situacao })}
              rotuloAria="Situação"
            />
          </div>
          <label className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Alertas (itens)</span>
            <span>
              <input
                type="checkbox"
                checked={formulario.comAlerta}
                onChange={(evento) => setFormulario({ ...formulario, comAlerta: evento.target.checked })}
              />{" "}
              Somente com alerta
            </span>
          </label>
          <div className={estilos.acoesFiltros}>
            <Botao type="submit">Aplicar filtros</Botao>
            <Botao type="button" variante="secundario" onClick={handleLimpar}>
              Limpar
            </Botao>
          </div>
        </form>
        {canonicosTruncados && (
          <p className={estilos.nota}>
            O seletor mostra os primeiros 200 produtos canônicos do caso. Para os demais, clique na linha do produto no
            resumo.
          </p>
        )}
      </Card>

      <div className={estilos.barraAcoes}>
        <Botao type="button" onClick={handleRecalcular} disabled={recalculando}>
          {recalculando ? "Enviando..." : "Recalcular"}
        </Botao>
        <Botao type="button" variante="secundario" onClick={recarregar}>
          Atualizar
        </Botao>
        <Link to={`/casos/${casoId}/auditoria-contagem/quantidade`} className={estilos.linkBotao}>
          Normalização de quantidade
        </Link>
        <span className={estilos.espacador} />
        <Botao
          type="button"
          variante="secundario"
          disabled={exportando !== null || !calculado}
          onClick={() => handleExportar("csv")}
        >
          {exportando === "csv" ? "Exportando..." : "Exportar CSV"}
        </Botao>
        <Botao
          type="button"
          variante="secundario"
          disabled={exportando !== null || !calculado}
          onClick={() => handleExportar("xlsx")}
        >
          {exportando === "xlsx" ? "Exportando..." : "Exportar XLSX"}
        </Botao>
      </div>
      <p className={estilos.nota}>A exportação usa os filtros atuais, inclusive sentido, situação, alertas e o produto clicado.</p>

      {calculado === false && (
        <div className={estilos.aviso} role="status">
          Contagem ainda não calculada. Clique em Recalcular para gerar os números deste caso.
        </div>
      )}
      {resumo.data?.ultima_falha && (
        <div className={estilos.aviso} role="alert">
          O último recálculo falhou em {formatarDataHora(resumo.data.ultima_falha.em)}: {resumo.data.ultima_falha.texto}.
          Os totais podem estar desatualizados.
        </div>
      )}
      {(resumo.data?.itens_sem_calculo ?? 0) > 0 && (
        <div className={estilos.aviso} role="status">
          {resumo.data?.itens_sem_calculo === 1
            ? "1 item ainda não entrou no cálculo."
            : `${resumo.data?.itens_sem_calculo} itens ainda não entraram no cálculo.`}{" "}
          Clique em Recalcular.
        </div>
      )}
      {(resumo.data?.itens_aguardando_quantidade ?? 0) > 0 && (
        <div className={estilos.aviso} role="status">
          {resumo.data?.itens_aguardando_quantidade === 1
            ? "1 item fora da conta aguarda normalização de quantidade."
            : `${resumo.data?.itens_aguardando_quantidade} itens fora da conta aguardam normalização de quantidade.`}{" "}
          Os totais abaixo são parciais enquanto isso.{" "}
          <Link to={`/casos/${casoId}/auditoria-contagem/quantidade`} className={estilos.linkAviso}>
            Abrir a fila
          </Link>
        </div>
      )}
      {calculado && <p className={estilos.calculadoEm}>Calculado em {formatarDataHora(calculadoEm)}</p>}

      {(resumo.isError || itens.isError) && (
        <div className={estilos.erro} role="alert">
          {((resumo.error ?? itens.error) as Error).message}
        </div>
      )}

      {calculado && (
        <Card>
          <h2 className={estilos.tituloSecao}>Resumo por produto</h2>
          {resumo.isLoading && <p className={estilos.vazio}>Carregando resumo...</p>}
          {resumo.data && resumo.data.produtos.length === 0 && (
            <p className={estilos.vazio}>Nenhum produto contado para esses filtros.</p>
          )}
          {resumo.data && resumo.data.produtos.length > 0 && (
            <div className={estilos.tabelaWrapper}>
              <table className={estilos.tabela}>
                <thead>
                  <tr>
                    <th aria-label="Expandir" />
                    <th>Produto</th>
                    <th>Marca</th>
                    <th>Unidade</th>
                    <th className={estilos.numero}>Entradas brutas</th>
                    <th className={estilos.numero}>Devoluções de compra</th>
                    <th className={estilos.numero}>Líquido</th>
                    <th className={estilos.numero}>Vendas</th>
                    <th className={estilos.numero}>Itens fora</th>
                  </tr>
                </thead>
                <tbody>
                  {resumo.data.produtos.map((produto) => {
                    const chave = chaveProduto(produto);
                    const expandido = expandidos.has(chave);
                    const selecionado = produtoDosItens !== null && chaveProduto(produtoDosItens) === chave;
                    const clicavel = produto.produto_canonico_id !== null;
                    return (
                      <Fragment key={chave}>
                        <tr
                          className={[
                            clicavel ? estilos.linhaClicavel : "",
                            selecionado ? estilos.linhaSelecionada : "",
                          ].join(" ")}
                          onClick={() => selecionarProduto(produto)}
                          title={clicavel ? "Clique para filtrar os itens deste produto" : undefined}
                        >
                          <td>
                            <button
                              type="button"
                              className={estilos.botaoExpandir}
                              aria-expanded={expandido}
                              aria-label={expandido ? "Ocultar anos" : "Mostrar por ano"}
                              onClick={(evento) => {
                                evento.stopPropagation();
                                alternarExpandido(chave);
                              }}
                            >
                              {expandido ? "▾" : "▸"}
                            </button>
                          </td>
                          <td>
                            {produto.produto}
                            {(produto.itens_aguardando_quantidade ?? 0) > 0 && (
                              <div className={estilos.avisoLinha}>
                                {produto.itens_aguardando_quantidade} itens fora da conta aguardando normalização de
                                quantidade.{" "}
                                <Link
                                  to={`/casos/${casoId}/auditoria-contagem/quantidade${
                                    produto.produto_canonico_id !== null
                                      ? `?produto_canonico_id=${produto.produto_canonico_id}`
                                      : ""
                                  }`}
                                  className={estilos.linkAviso}
                                  onClick={(evento) => evento.stopPropagation()}
                                >
                                  Ver fila
                                </Link>
                              </div>
                            )}
                          </td>
                          <td>{produto.marca ?? "-"}</td>
                          <td>{produto.unidade ?? "-"}</td>
                          <td className={estilos.numero}>{formatarDecimal(produto.entradas_brutas)}</td>
                          <td className={estilos.numero}>{formatarDecimal(produto.devolucoes_compra)}</td>
                          <td className={`${estilos.numero} ${estilos.liquido}`}>
                            {formatarDecimal(produto.liquido)}
                            {produto.total_parcial && (
                              <span
                                className={estilos.seloParcial}
                                title="Há itens fora da conta aguardando normalização de quantidade: este total está incompleto."
                              >
                                parcial
                              </span>
                            )}
                          </td>
                          <td className={estilos.numero}>{formatarDecimal(produto.vendas)}</td>
                          <td className={`${estilos.numero} ${produto.itens_fora > 0 ? estilos.textoErro : ""}`}>
                            {produto.itens_fora}
                          </td>
                        </tr>
                        {expandido &&
                          produto.por_ano.map((ano) => (
                            <tr key={`${chave}-${ano.ano ?? "sem"}`} className={estilos.linhaAno}>
                              <td />
                              <td colSpan={3}>{ano.ano ?? "Sem data"}</td>
                              <td className={estilos.numero}>{formatarDecimal(ano.entradas_brutas)}</td>
                              <td className={estilos.numero}>{formatarDecimal(ano.devolucoes_compra)}</td>
                              <td className={estilos.numero}>{formatarDecimal(ano.liquido)}</td>
                              <td className={estilos.numero}>{formatarDecimal(ano.vendas)}</td>
                              <td />
                            </tr>
                          ))}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {calculado && (
        <Card>
          <h2 className={estilos.tituloSecao}>CFOPs sem categoria</h2>
          <p className={estilos.nota}>
            CFOPs que a tabela não conhece. Os itens ficam fora da conta até o escritório definir a categoria.
          </p>
          {cfopsSemCategoria.isLoading && <p className={estilos.vazio}>Carregando...</p>}
          {cfopsSemCategoria.isError && (
            <div className={estilos.erro} role="alert">
              {(cfopsSemCategoria.error as Error).message}
            </div>
          )}
          {cfopsSemCategoria.data && cfopsSemCategoria.data.length === 0 && (
            <p className={estilos.vazio}>Nenhum CFOP sem categoria.</p>
          )}
          {cfopsSemCategoria.data && cfopsSemCategoria.data.length > 0 && (
            <div className={estilos.tabelaWrapper}>
              <table className={estilos.tabela}>
                <thead>
                  <tr>
                    <th>CFOP</th>
                    <th className={estilos.numero}>Itens</th>
                    <th>Exemplo (descrição)</th>
                    <th>Exemplo (chave)</th>
                  </tr>
                </thead>
                <tbody>
                  {cfopsSemCategoria.data.map((grupo) => (
                    <tr key={grupo.cfop ?? "sem"}>
                      <td>{grupo.cfop ?? "-"}</td>
                      <td className={estilos.numero}>{grupo.itens}</td>
                      <td className={estilos.descricao}>{grupo.exemplo_descricao ?? "-"}</td>
                      <td className={estilos.chave}>{grupo.exemplo_chave ?? "-"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {calculado && (
        <Card>
          <h2 className={estilos.tituloSecao}>Itens fora da conta por motivo</h2>
          <p className={estilos.nota}>Caso inteiro, sem os filtros de período e produto.</p>
          {foraPorMotivo.isLoading && <p className={estilos.vazio}>Carregando...</p>}
          {foraPorMotivo.isError && (
            <div className={estilos.erro} role="alert">
              {(foraPorMotivo.error as Error).message}
            </div>
          )}
          {foraPorMotivo.data && foraPorMotivo.data.length === 0 && (
            <p className={estilos.vazio}>Nenhum item fora da conta.</p>
          )}
          {foraPorMotivo.data && foraPorMotivo.data.length > 0 && (
            <div className={estilos.tabelaWrapper}>
              <table className={estilos.tabela}>
                <thead>
                  <tr>
                    <th>Motivo</th>
                    <th>Código</th>
                    <th className={estilos.numero}>Itens</th>
                  </tr>
                </thead>
                <tbody>
                  {foraPorMotivo.data.map((grupo) => (
                    <tr key={grupo.motivo_codigo}>
                      <td>{grupo.rotulo}</td>
                      <td>{grupo.motivo_codigo}</td>
                      <td className={estilos.numero}>{grupo.itens}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <Card>
        <div className={estilos.cabecalhoItens}>
          <h2 className={estilos.tituloSecao}>Itens</h2>
          {produtoDosItens && (
            <span className={estilos.chipProduto}>
              Produto: {produtoDosItens.produto}
              <button
                type="button"
                className={estilos.removerChip}
                aria-label="Remover filtro de produto"
                onClick={() => {
                  setProdutoDosItens(null);
                  setOffset(0);
                }}
              >
                ×
              </button>
            </span>
          )}
          {itens.data && (
            <span className={estilos.nota}>
              {itens.data.total === 0
                ? "Nenhum item"
                : `${offset + 1} a ${Math.min(offset + LIMITE_ITENS, itens.data.total)} de ${itens.data.total}`}
            </span>
          )}
        </div>
        {itens.isLoading && <p className={estilos.vazio}>Carregando itens...</p>}
        {itens.data && itens.data.itens.length === 0 && (
          <p className={estilos.vazio}>Nenhum item para esses filtros.</p>
        )}
        {itens.data && itens.data.itens.length > 0 && (
          <div className={estilos.tabelaWrapper}>
            <table className={estilos.tabela}>
              <thead>
                <tr>
                  <th>Chave</th>
                  <th className={estilos.numero}>nItem</th>
                  <th>Data</th>
                  <th>Emitente</th>
                  <th>Descrição</th>
                  <th className={estilos.numero}>uCom / qCom</th>
                  <th className={estilos.numero}>Qtd. convertida</th>
                  <th className={estilos.numero}>Qtd. na conta</th>
                  <th>Unid.</th>
                  <th>Fator</th>
                  <th>Situação</th>
                  <th>Motivo</th>
                  <th>Marca / origem</th>
                  <th>Alertas</th>
                </tr>
              </thead>
              <tbody>
                {itens.data.itens.map((item) => {
                  const fora = item.situacao === "fora";
                  const comAlerta = item.alertas !== "";
                  return (
                    <tr
                      key={item.item_id}
                      className={fora ? estilos.linhaFora : comAlerta ? estilos.linhaAlerta : undefined}
                    >
                      <td className={estilos.chave}>
                        <Link to={`/casos/${casoId}/notas/${item.nota_id}`} title={item.chave_acesso}>
                          {item.chave_acesso}
                        </Link>
                      </td>
                      <td className={estilos.numero}>{item.numero_item ?? "-"}</td>
                      <td>{formatarData(item.data_emissao)}</td>
                      <td>{item.emitente_nome ?? "-"}</td>
                      <td className={estilos.descricao}>{item.descricao_original}</td>
                      <td className={estilos.numero}>
                        {item.unidade ?? "-"} {formatarDecimal(item.quantidade, 4)}
                      </td>
                      <td className={estilos.numero}>{formatarDecimal(item.quantidade_convertida)}</td>
                      <td className={estilos.numero}>{quantidadeNaConta(item)}</td>
                      <td>{item.unidade_final ?? "-"}</td>
                      <td>{item.fator ?? "-"}</td>
                      <td>{item.situacao ? ROTULO_SITUACAO[item.situacao] : "Não calculado"}</td>
                      <td>{item.motivo ?? "-"}</td>
                      <td title={item.marca_evidencia ?? undefined}>
                        {item.marca ?? "-"}
                        {item.marca_origem ? ` (${item.marca_origem})` : ""}
                      </td>
                      <td className={comAlerta ? estilos.textoAlerta : undefined}>{item.alertas || "-"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {itens.data && <Paginacao offset={offset} limite={LIMITE_ITENS} total={itens.data.total} onMudar={setOffset} />}
      </Card>
    </div>
  );
}
