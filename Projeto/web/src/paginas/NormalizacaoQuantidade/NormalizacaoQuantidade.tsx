import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErroApi } from "../../api/cliente";
import { listarCanonicos } from "../../api/produtos";
import {
  confirmarLote,
  desativarRegra,
  listarGruposQuantidade,
  listarItensDoGrupo,
  listarRegras,
  obterEstadoRecalculo,
  type AssinaturaGrupo,
  type EstadoRecalculo,
  type CamposRegra,
  type ConfiancaSugestao,
  type EscopoRegra,
  type GrupoQuantidade,
  type ItemDoGrupo,
  type RegraConversao,
  type ResultadoLote,
} from "../../api/quantidade";
import { useAuth } from "../../auth/ContextoAuth";
import { ehAdministrador } from "../../auth/papeis";
import { Badge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { Card } from "../../componentes/Card";
import { FiltroProdutoCanonico } from "../../componentes/FiltroProdutoCanonico";
import { Modal } from "../../componentes/Modal";
import { Paginacao } from "../../componentes/Paginacao";
import { Select, type OpcaoSelect } from "../../componentes/Select";
import { useToast } from "../../componentes/Toast";
import { formatarDecimal } from "../../utilitarios/formatarDecimal";
import { ModalRegra } from "./ModalRegra";
import { ROTULO_CONFIANCA, ROTULO_ESCOPO, camposDaRegra, descreverRegra, regraDaAssinatura, regraDaSugestao } from "./regraUtil";
import estilos from "./NormalizacaoQuantidade.module.css";

const LIMITE_GRUPOS = 20;
const LIMITE_ITENS_GRUPO = 20;
const INTERVALO_ESTADO_MS = 2000;
const ESPERA_SEM_SINAL_MS = 20000;
const ESPERA_MAXIMA_MS = 180000;
const TODOS = "todos";

const OPCOES_CONFIANCA: OpcaoSelect<ConfiancaSugestao | typeof TODOS>[] = [
  { valor: TODOS, rotulo: "Todas as confianças" },
  { valor: "media", rotulo: "Sugestão média" },
  { valor: "baixa", rotulo: "Baixa ou sem sugestão" },
];

const MENSAGEM_RECALCULO =
  "O recálculo da contagem foi enfileirado: os totais do resumo se atualizam em instantes.";

function mensagemDe(excecao: unknown): string {
  return excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.";
}

function chaveGrupo(a: AssinaturaGrupo): string {
  return JSON.stringify([a.familia_unidade, a.contador, a.peso_lido_kg, a.produto_canonico_id]);
}

function formatarData(iso: string | null): string {
  if (!iso) return "-";
  const [ano, mes, dia] = iso.slice(0, 10).split("-");
  return ano && mes && dia ? `${dia}/${mes}/${ano}` : iso;
}

function autoria(nome: string | null, iso: string | null): string {
  return `${nome ?? "sistema"}, ${formatarData(iso)}`;
}

function descreverAssinatura(a: AssinaturaGrupo): string {
  const partes = [a.familia_unidade ?? "sem unidade"];
  if (a.contador) partes.push(`contador ${a.contador}`);
  if (a.peso_lido_kg) partes.push(`peso lido ${formatarDecimal(a.peso_lido_kg)} kg`);
  return partes.join(", ");
}

interface EstadoModalRegra {
  titulo: string;
  inicial: CamposRegra;
  grupo?: GrupoQuantidade;
  itemFixo?: { id: number; descricao: string | null };
  regraAlterar?: RegraConversao;
}

export function NormalizacaoQuantidade() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const [parametros, setParametros] = useSearchParams();
  const { usuario } = useAuth();
  const ehAdmin = ehAdministrador(usuario?.role);
  const { notificar } = useToast();
  const queryClient = useQueryClient();

  const produtoParametro = parametros.get("produto_canonico_id");
  const produtoId = produtoParametro && Number.isFinite(Number(produtoParametro)) ? Number(produtoParametro) : undefined;
  const [confianca, setConfianca] = useState<ConfiancaSugestao | typeof TODOS>(TODOS);
  const [offset, setOffset] = useState(0);
  const [expandidos, setExpandidos] = useState<Set<string>>(new Set());
  const [modalRegra, setModalRegra] = useState<EstadoModalRegra | null>(null);
  const [desfazendo, setDesfazendo] = useState<RegraConversao | null>(null);
  const [confirmandoLote, setConfirmandoLote] = useState(false);
  const [resultadoLote, setResultadoLote] = useState<ResultadoLote | null>(null);
  const [mostrarInativas, setMostrarInativas] = useState(false);
  const temporizador = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [aguardandoRecalculo, setAguardandoRecalculo] = useState(false);

  useEffect(() => {
    setOffset(0);
    setExpandidos(new Set());
    setResultadoLote(null);
  }, [casoIdNumero, produtoId, confianca]);

  useEffect(
    () => () => {
      if (temporizador.current) clearTimeout(temporizador.current);
    },
    []
  );

  const filtros = {
    clienteCasoId: casoIdNumero,
    confianca: confianca === TODOS ? undefined : confianca,
    produtoCanonicoId: produtoId,
  };

  const grupos = useQuery({
    queryKey: ["quantidade-pendentes", filtros, offset],
    queryFn: () => listarGruposQuantidade(filtros, { limit: LIMITE_GRUPOS, offset }),
    enabled: Number.isFinite(casoIdNumero),
  });

  const regras = useQuery({
    queryKey: ["quantidade-regras", casoIdNumero],
    queryFn: () => listarRegras(casoIdNumero),
    enabled: Number.isFinite(casoIdNumero),
  });

  const canonicos = useQuery({
    queryKey: ["contagem-canonicos", casoIdNumero],
    queryFn: () => listarCanonicos({ clienteCasoId: casoIdNumero, limit: 200 }),
    enabled: Number.isFinite(casoIdNumero),
  });

  // Nome do produto filtrado (o filtro pode chegar pelo link, só com o id).
  const nomeProdutoFiltrado =
    produtoId === undefined
      ? undefined
      : (canonicos.data?.itens.find((canonico) => canonico.id === produtoId)?.nome_canonico ??
        grupos.data?.grupos.find((grupo) => grupo.produto_canonico_id === produtoId)?.produto ??
        undefined);

  function mudarProduto(id: number | undefined) {
    const proximo = new URLSearchParams(parametros);
    if (id === undefined) proximo.delete("produto_canonico_id");
    else proximo.set("produto_canonico_id", String(id));
    setParametros(proximo, { replace: true });
  }

  function invalidarTudo() {
    for (const chave of [
      "quantidade-pendentes",
      "quantidade-itens-grupo",
      "quantidade-regras",
      "contagem-resumo",
      "contagem-itens",
      "contagem-fora-por-motivo",
    ]) {
      void queryClient.invalidateQueries({ queryKey: [chave] });
    }
  }

  function pararEspera() {
    if (temporizador.current) clearTimeout(temporizador.current);
    temporizador.current = null;
    setAguardandoRecalculo(false);
  }

  /**
   * Depois de gravar: invalida as queries na hora (a lista de regras já mudou) e
   * consulta o estado do recálculo, que é assíncrono, até ele terminar. Termina
   * quando o recálculo foi visto rodando e parou, ou quando o horário do último
   * cálculo mudou. Se nada disso aparece em ESPERA_SEM_SINAL_MS, o recálculo
   * provavelmente terminou antes da primeira consulta (caso pequeno), e a
   * recarga da primeira consulta já basta. ESPERA_MAXIMA_MS é o teto.
   */
  function aposGravar(mensagem: string) {
    notificar(`${mensagem} ${MENSAGEM_RECALCULO}`, "sucesso");
    invalidarTudo();
    pararEspera();
    setAguardandoRecalculo(true);
    const inicio = Date.now();
    let inicial: string | null | undefined;
    let vistoRodando = false;

    async function consultar() {
      let estado: EstadoRecalculo | null = null;
      try {
        estado = await obterEstadoRecalculo(casoIdNumero);
      } catch {
        estado = null; // falha de rede: tenta de novo no próximo intervalo
      }
      const decorrido = Date.now() - inicio;
      if (estado) {
        if (inicial === undefined) {
          inicial = estado.calculado_em;
          if (!estado.recalculando) invalidarTudo();
        }
        if (estado.recalculando) {
          vistoRodando = true;
        } else if (vistoRodando || estado.calculado_em !== inicial) {
          invalidarTudo();
          pararEspera();
          return;
        } else if (decorrido >= ESPERA_SEM_SINAL_MS) {
          pararEspera();
          return;
        }
      }
      if (decorrido >= ESPERA_MAXIMA_MS) {
        invalidarTudo();
        pararEspera();
        return;
      }
      temporizador.current = setTimeout(() => void consultar(), INTERVALO_ESTADO_MS);
    }

    temporizador.current = setTimeout(() => void consultar(), INTERVALO_ESTADO_MS);
  }

  const mutLote = useMutation({
    mutationFn: (assinaturas: AssinaturaGrupo[]) => confirmarLote(casoIdNumero, assinaturas),
    onSuccess: (resultado) => {
      setConfirmandoLote(false);
      setResultadoLote(resultado);
      aposGravar(
        `${resultado.criadas.length} ${resultado.criadas.length === 1 ? "regra criada" : "regras criadas"} em lote (${resultado.itens_confirmados} itens).`
      );
    },
    onError: (excecao) => {
      setConfirmandoLote(false);
      notificar(mensagemDe(excecao), "erro");
    },
  });

  const mutDesfazer = useMutation({
    mutationFn: (regra: RegraConversao) => desativarRegra(regra.id),
    onSuccess: (regra) => {
      setDesfazendo(null);
      aposGravar(`Regra #${regra.id} desfeita (desativada).`);
    },
    onError: (excecao) => {
      setDesfazendo(null);
      notificar(mensagemDe(excecao), "erro");
    },
  });

  function alternarExpandido(chave: string) {
    setExpandidos((atual) => {
      const proximo = new Set(atual);
      if (proximo.has(chave)) proximo.delete(chave);
      else proximo.add(chave);
      return proximo;
    });
  }

  function abrirConfirmar(grupo: GrupoQuantidade) {
    // Produto conhecido: regra de produto + unidade. Sem produto: o escopo item (que o formulário deixa trocar).
    const escopo: EscopoRegra = grupo.assinatura.produto_canonico_id ? "produto_unidade" : "item";
    setModalRegra({
      titulo: "Confirmar sugestão",
      inicial: regraDaSugestao(grupo, escopo),
      grupo,
    });
  }

  function abrirCriar(grupo: GrupoQuantidade) {
    const escopo: EscopoRegra = grupo.assinatura.produto_canonico_id ? "produto_unidade" : "item";
    setModalRegra({
      titulo: grupo.sugestao ? "Corrigir regra" : "Criar regra",
      inicial: grupo.sugestao ? regraDaSugestao(grupo, escopo) : regraDaAssinatura(grupo.assinatura, escopo, "KG"),
      grupo,
    });
  }

  function abrirRegraDoItem(grupo: GrupoQuantidade, item: ItemDoGrupo) {
    setModalRegra({
      titulo: "Regra para este item",
      inicial: regraDaSugestao(grupo, "item"),
      grupo,
      itemFixo: { id: item.item_id, descricao: item.descricao_original },
    });
  }

  const gruposMedios = (grupos.data?.grupos ?? []).filter(
    (grupo) => grupo.sugestao?.confianca === "media" && !grupo.sugestao_mista
  );
  const itensDosMedios = gruposMedios.reduce((total, grupo) => total + grupo.itens, 0);
  const regrasVisiveis = (regras.data?.itens ?? []).filter((regra) => mostrarInativas || regra.ativa);

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Normalização de quantidade</h1>
        <p className={estilos.subtitulo}>
          Itens fora da conta porque o sistema não sabe converter a quantidade para a unidade de contagem do produto. Cada
          grupo reúne itens parecidos: uma regra resolve o grupo todo, e nada é gravado sem prévia.{" "}
          <Link to={`/casos/${casoId}/auditoria-contagem`} className={estilos.link}>
            Voltar à auditoria de contagem
          </Link>
        </p>
      </div>

      {!ehAdmin && (
        <div className={estilos.aviso} role="status">
          Somente administradores gravam, alteram ou desfazem regras. Você pode simular uma regra e ver a prévia.
        </div>
      )}

      {aguardandoRecalculo && (
        <div className={estilos.aviso} role="status">
          Recalculando a contagem do caso. A fila e os totais se atualizam sozinhos quando o recálculo terminar.
        </div>
      )}

      <Card>
        <div className={estilos.filtros}>
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Confiança da sugestão</span>
            <Select valor={confianca} opcoes={OPCOES_CONFIANCA} onMudar={setConfianca} rotuloAria="Confiança da sugestão" />
          </div>
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Produto canônico</span>
            <FiltroProdutoCanonico
              casoId={casoIdNumero}
              valorId={produtoId}
              nomeValor={nomeProdutoFiltrado}
              onMudar={mudarProduto}
              rotuloAria="Produto canônico"
            />
          </div>
          <div className={estilos.acoesFiltros}>
            <Botao
              type="button"
              disabled={!ehAdmin || gruposMedios.length === 0 || mutLote.isPending}
              title={
                !ehAdmin
                  ? "Só administradores confirmam em lote."
                  : gruposMedios.length === 0
                    ? "Nenhum grupo com sugestão média nesta página."
                    : undefined
              }
              onClick={() => setConfirmandoLote(true)}
            >
              Confirmar médias desta página ({gruposMedios.length})
            </Botao>
          </div>
        </div>
      </Card>

      {resultadoLote && <ResultadoDoLote resultado={resultadoLote} onFechar={() => setResultadoLote(null)} />}

      {grupos.isError && (
        <div className={estilos.erro} role="alert">
          {(grupos.error as Error).message}
        </div>
      )}

      <Card>
        <div className={estilos.cabecalhoSecao}>
          <h2 className={estilos.tituloSecao}>Fila de grupos</h2>
          {grupos.data && (
            <span className={estilos.nota}>
              {grupos.data.total} {grupos.data.total === 1 ? "grupo" : "grupos"}, {grupos.data.total_itens}{" "}
              {grupos.data.total_itens === 1 ? "item" : "itens"}. Ordenados pelo maior impacto em R$.
            </span>
          )}
        </div>
        {grupos.isLoading && <p className={estilos.vazio}>Carregando fila...</p>}
        {grupos.data && grupos.data.grupos.length === 0 && (
          <p className={estilos.vazio}>Nenhum item aguardando normalização de quantidade neste filtro.</p>
        )}
        {grupos.data && grupos.data.grupos.length > 0 && (
          <div className={estilos.tabelaWrapper}>
            <table className={estilos.tabela}>
              <thead>
                <tr>
                  <th aria-label="Expandir" />
                  <th>Produto / grupo</th>
                  <th className={estilos.numero}>Itens</th>
                  <th className={estilos.numero}>Notas</th>
                  <th className={estilos.numero}>Impacto (R$)</th>
                  <th className={estilos.numero}>Impacto (kg)</th>
                  <th>Exemplos</th>
                  <th>Sugestão</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {grupos.data.grupos.map((grupo) => {
                  const chave = chaveGrupo(grupo.assinatura);
                  const expandido = expandidos.has(chave);
                  return (
                    <Fragment key={chave}>
                      <tr>
                        <td>
                          <button
                            type="button"
                            className={estilos.botaoExpandir}
                            aria-expanded={expandido}
                            aria-label={expandido ? "Ocultar itens" : "Ver itens do grupo"}
                            onClick={() => alternarExpandido(chave)}
                          >
                            {expandido ? "▾" : "▸"}
                          </button>
                        </td>
                        <td>
                          <div className={estilos.negrito}>{grupo.produto ?? "Sem produto normalizado"}</div>
                          <div className={estilos.nota}>
                            {descreverAssinatura(grupo.assinatura)} · unidades: {grupo.unidades.join(", ") || "-"} · conta em{" "}
                            {grupo.unidade_contagem}
                          </div>
                        </td>
                        <td className={estilos.numero}>{grupo.itens}</td>
                        <td className={estilos.numero}>{grupo.notas}</td>
                        <td className={estilos.numero}>{formatarDecimal(grupo.impacto_valor, 2)}</td>
                        <td className={estilos.numero}>{grupo.impacto_kg ? formatarDecimal(grupo.impacto_kg) : "-"}</td>
                        <td className={estilos.exemplos}>
                          {grupo.exemplos.map((exemplo) => (
                            <div key={exemplo}>{exemplo}</div>
                          ))}
                        </td>
                        <td className={estilos.colunaSugestao}>
                          <Sugestao grupo={grupo} />
                        </td>
                        <td>
                          <div className={estilos.acoes}>
                            {ehAdmin && grupo.sugestao && !grupo.sugestao_mista && (
                              <Botao type="button" onClick={() => abrirConfirmar(grupo)}>
                                Confirmar
                              </Botao>
                            )}
                            <Botao
                              type="button"
                              variante="secundario"
                              onClick={() => abrirCriar(grupo)}
                              title={ehAdmin ? undefined : "Simula a regra e mostra a prévia; só administradores gravam."}
                            >
                              {ehAdmin ? (grupo.sugestao ? "Corrigir" : "Criar regra") : "Simular regra"}
                            </Botao>
                          </div>
                        </td>
                      </tr>
                      {expandido && (
                        <tr className={estilos.linhaExpandida}>
                          <td />
                          <td colSpan={8}>
                            <ItensDoGrupo
                              casoId={casoIdNumero}
                              casoRota={casoId ?? ""}
                              grupo={grupo}
                              ehAdmin={ehAdmin}
                              onRegraDoItem={(item) => abrirRegraDoItem(grupo, item)}
                            />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {grupos.data && <Paginacao offset={offset} limite={LIMITE_GRUPOS} total={grupos.data.total} onMudar={setOffset} />}
      </Card>

      <Card>
        <div className={estilos.cabecalhoSecao}>
          <h2 className={estilos.tituloSecao}>Regras do caso</h2>
          <label className={estilos.checkLinha}>
            <input type="checkbox" checked={mostrarInativas} onChange={(evento) => setMostrarInativas(evento.target.checked)} />
            Mostrar regras desativadas
          </label>
        </div>
        <p className={estilos.nota}>
          Regras nunca são apagadas: Desfazer desativa e Alterar troca a regra por uma nova. Ambos recalculam a contagem.
        </p>
        {regras.isLoading && <p className={estilos.vazio}>Carregando regras...</p>}
        {regras.isError && (
          <div className={estilos.erro} role="alert">
            {(regras.error as Error).message}
          </div>
        )}
        {regras.data && regrasVisiveis.length === 0 && <p className={estilos.vazio}>Nenhuma regra neste caso.</p>}
        {regrasVisiveis.length > 0 && (
          <div className={estilos.tabelaWrapper}>
            <table className={estilos.tabela}>
              <thead>
                <tr>
                  <th className={estilos.numero}>#</th>
                  <th>Escopo</th>
                  <th>Aplica-se a</th>
                  <th>Regra</th>
                  <th>Situação</th>
                  <th>Criada / desativada</th>
                  <th>Observação</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {regrasVisiveis.map((regra) => (
                  <tr key={regra.id} className={regra.ativa ? undefined : estilos.linhaInativa}>
                    <td className={estilos.numero}>{regra.id}</td>
                    <td>{ROTULO_ESCOPO[regra.escopo]}</td>
                    <td>
                      {regra.escopo === "item"
                        ? (regra.item_descricao ?? `Item ${regra.item_nota_id}`)
                        : regra.escopo === "produto_unidade"
                          ? (regra.produto ?? `Produto ${regra.produto_canonico_id}`)
                          : "Todo o caso"}
                    </td>
                    <td>{descreverRegra(regra)}</td>
                    <td>
                      <Badge status={regra.ativa ? "sucesso" : "neutro"} rotulo={regra.ativa ? "Ativa" : "Desativada"} />
                      {regra.substitui_regra_id && <div className={estilos.nota}>substitui #{regra.substitui_regra_id}</div>}
                    </td>
                    <td>
                      <div>{autoria(regra.criado_por_nome, regra.criado_em)}</div>
                      {regra.desativada_em && (
                        <div className={estilos.nota}>
                          desativada: {autoria(regra.desativada_por_nome, regra.desativada_em)}
                        </div>
                      )}
                    </td>
                    <td>{regra.observacao ?? "-"}</td>
                    <td>
                      {regra.ativa && ehAdmin && (
                        <div className={estilos.acoes}>
                          <Botao
                            type="button"
                            variante="secundario"
                            onClick={() =>
                              setModalRegra({
                                titulo: `Alterar regra #${regra.id}`,
                                inicial: camposDaRegra(regra),
                                regraAlterar: regra,
                              })
                            }
                          >
                            Alterar
                          </Botao>
                          <Botao type="button" variante="secundario" onClick={() => setDesfazendo(regra)}>
                            Desfazer
                          </Botao>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {modalRegra && (
        <ModalRegra
          casoId={casoIdNumero}
          titulo={modalRegra.titulo}
          inicial={modalRegra.inicial}
          grupo={modalRegra.grupo}
          itemFixo={modalRegra.itemFixo}
          regraAlterar={modalRegra.regraAlterar}
          podeGravar={ehAdmin}
          onFechar={() => setModalRegra(null)}
          onGravado={() => {
            setModalRegra(null);
            aposGravar("Regra gravada.");
          }}
        />
      )}

      {desfazendo && (
        <Modal
          aberto
          onFechar={() => setDesfazendo(null)}
          titulo={`Desfazer a regra #${desfazendo.id}?`}
          descricao="A regra é desativada (não apagada) e a contagem do caso é recalculada."
        >
          <p className={estilos.resumoRegra}>{descreverRegra(desfazendo)}</p>
          <div className={estilos.acoesModal}>
            <Botao type="button" variante="secundario" onClick={() => setDesfazendo(null)}>
              Cancelar
            </Botao>
            <Botao type="button" onClick={() => mutDesfazer.mutate(desfazendo)} disabled={mutDesfazer.isPending}>
              {mutDesfazer.isPending ? "Desfazendo..." : "Desfazer regra"}
            </Botao>
          </div>
        </Modal>
      )}

      {confirmandoLote && (
        <Modal
          aberto
          onFechar={() => setConfirmandoLote(false)}
          titulo="Confirmar sugestões médias em lote"
          descricao="Sem prévia individual: cada regra é conferida pelo servidor contra o fator sugerido antes de gravar."
        >
          <p className={estilos.nota}>
            {gruposMedios.length} {gruposMedios.length === 1 ? "grupo" : "grupos"} ({itensDosMedios} itens) desta página
            com sugestão média. Grupo com produto vira uma regra de produto + unidade; grupo sem produto vira uma regra por
            item. Grupos que o servidor não conseguir reproduzir ficam de fora, com o motivo. O lote aceita até 50 grupos e
            500 itens.
          </p>
          <div className={estilos.acoesModal}>
            <Botao type="button" variante="secundario" onClick={() => setConfirmandoLote(false)}>
              Cancelar
            </Botao>
            <Botao
              type="button"
              disabled={mutLote.isPending}
              onClick={() => mutLote.mutate(gruposMedios.map((grupo) => grupo.assinatura))}
            >
              {mutLote.isPending ? "Confirmando..." : "Confirmar em lote"}
            </Botao>
          </div>
        </Modal>
      )}
    </div>
  );
}

function Sugestao({ grupo }: { grupo: GrupoQuantidade }) {
  if (grupo.sugestao_mista) {
    return (
      <span className={estilos.nota} title="Os itens do grupo têm sugestões diferentes: crie a regra manualmente.">
        Sugestão mista
      </span>
    );
  }
  const sugestao = grupo.sugestao;
  if (!sugestao) return <span className={estilos.nota}>Sem sugestão</span>;
  return (
    <div>
      <div className={estilos.negrito}>
        fator {formatarDecimal(sugestao.fator, 6)} {sugestao.unidade ?? ""} por unidade comercial{" "}
        <span className={estilos.chipConfianca}>
          confiança {sugestao.confianca ? (ROTULO_CONFIANCA[sugestao.confianca] ?? sugestao.confianca) : "-"}
        </span>
      </div>
      {sugestao.evidencia && <div className={estilos.nota}>{sugestao.evidencia}</div>}
    </div>
  );
}

interface ItensDoGrupoProps {
  casoId: number;
  casoRota: string;
  grupo: GrupoQuantidade;
  ehAdmin: boolean;
  onRegraDoItem: (item: ItemDoGrupo) => void;
}

function ItensDoGrupo({ casoId, casoRota, grupo, ehAdmin, onRegraDoItem }: ItensDoGrupoProps) {
  const [offset, setOffset] = useState(0);
  const itens = useQuery({
    queryKey: ["quantidade-itens-grupo", casoId, grupo.assinatura, offset],
    queryFn: () => listarItensDoGrupo(casoId, grupo.assinatura, { limit: LIMITE_ITENS_GRUPO, offset }),
  });
  return (
    <div>
      {itens.isLoading && <p className={estilos.vazio}>Carregando itens...</p>}
      {itens.isError && (
        <div className={estilos.erro} role="alert">
          {(itens.error as Error).message}
        </div>
      )}
      {itens.data && (
        <div className={estilos.tabelaWrapper}>
          <table className={estilos.tabela}>
            <thead>
              <tr>
                <th>Nota</th>
                <th>Data</th>
                <th>Descrição</th>
                <th className={estilos.numero}>uCom / qCom</th>
                <th className={estilos.numero}>Valor (R$)</th>
                <th>Motivo original</th>
                <th>Sugestão do item</th>
                <th aria-label="Ações" />
              </tr>
            </thead>
            <tbody>
              {itens.data.itens.map((item) => (
                <tr key={item.item_id}>
                  <td>
                    <Link to={`/casos/${casoRota}/notas/${item.nota_id}`} className={estilos.link}>
                      {item.numero_nota ?? item.nota_id}
                    </Link>
                  </td>
                  <td>{formatarData(item.data_emissao)}</td>
                  <td className={estilos.descricao}>{item.descricao_original}</td>
                  <td className={estilos.numero}>
                    {item.unidade ?? "-"} {formatarDecimal(item.quantidade, 4)}
                  </td>
                  <td className={estilos.numero}>{formatarDecimal(item.valor_total, 2)}</td>
                  <td>{item.motivo_conversao ?? item.motivo_codigo ?? "-"}</td>
                  <td>
                    {item.fator_sugerido
                      ? `${formatarDecimal(item.fator_sugerido, 6)} ${item.unidade_sugerida ?? ""} (${item.confianca_sugestao ?? "-"})`
                      : "-"}
                    {item.evidencia_sugestao && <div className={estilos.nota}>{item.evidencia_sugestao}</div>}
                  </td>
                  <td>
                    <Botao
                      type="button"
                      variante="secundario"
                      onClick={() => onRegraDoItem(item)}
                      title={ehAdmin ? undefined : "Simula a regra e mostra a prévia; só administradores gravam."}
                    >
                      {ehAdmin ? "Regra do item" : "Simular"}
                    </Botao>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {itens.data && <Paginacao offset={offset} limite={LIMITE_ITENS_GRUPO} total={itens.data.total} onMudar={setOffset} />}
    </div>
  );
}

function ResultadoDoLote({ resultado, onFechar }: { resultado: ResultadoLote; onFechar: () => void }) {
  return (
    <Card>
      <div className={estilos.cabecalhoSecao}>
        <h2 className={estilos.tituloSecao}>Resultado do lote</h2>
        <Botao type="button" variante="secundario" onClick={onFechar}>
          Fechar
        </Botao>
      </div>
      <p className={estilos.nota}>
        {resultado.criadas.length} {resultado.criadas.length === 1 ? "regra criada" : "regras criadas"} ({resultado.itens_confirmados}{" "}
        itens) e {resultado.ignoradas.length} {resultado.ignoradas.length === 1 ? "grupo ignorado" : "grupos ignorados"}.{" "}
        {MENSAGEM_RECALCULO}
      </p>
      {resultado.ignoradas.length > 0 && (
        <div className={estilos.tabelaWrapper}>
          <table className={estilos.tabela}>
            <thead>
              <tr>
                <th>Grupo ignorado</th>
                <th>Motivo</th>
              </tr>
            </thead>
            <tbody>
              {resultado.ignoradas.map((ignorada) => (
                <tr key={chaveGrupo(ignorada.assinatura)}>
                  <td>
                    {descreverAssinatura(ignorada.assinatura)}
                    {ignorada.assinatura.produto_canonico_id ? ` (produto #${ignorada.assinatura.produto_canonico_id})` : ""}
                  </td>
                  <td>{ignorada.motivo}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
