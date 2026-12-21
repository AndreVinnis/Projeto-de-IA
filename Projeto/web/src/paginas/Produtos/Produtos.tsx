import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  confirmarSugestao,
  confirmarSugestoesLote,
  contarItensSemSugestao,
  corrigirSugestao,
  dispararNormalizacao,
  editarCanonico,
  listarCanonicos,
  listarDescricoes,
  listarSugestoes,
  normalizacaoEmAndamento,
  rejeitarSugestao,
  rejeitarSugestoesLote,
  statusNormalizacao,
  transferirCanonico,
} from "../../api/produtos";
import { useCategoriasDoCaso } from "../../api/useCategoriasDoCaso";
import { useAuth } from "../../auth/ContextoAuth";
import { ehAdministrador } from "../../auth/papeis";
import { ErroApi } from "../../api/cliente";
import type { GrupoDescricao, OrigemSugestao, TipoNota, ProdutoCanonico, ResultadoRevisao, StatusRevisao, SugestaoNormalizacao } from "../../api/tipos";
import { Badge, type StatusBadge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { CampoTexto } from "../../componentes/CampoTexto";
import { Card } from "../../componentes/Card";
import { Modal } from "../../componentes/Modal";
import { Paginacao } from "../../componentes/Paginacao";
import { SeletorProdutoCanonico } from "../../componentes/SeletorProdutoCanonico/SeletorProdutoCanonico";
import { SeletorCategoria } from "../../componentes/SeletorCategoria";
import { Tabela, type ColunaTabela } from "../../componentes/Tabela";
import { useToast } from "../../componentes/Toast";
import { AbaVocabulario } from "./AbaVocabulario";
import { CardAgente } from "./CardAgente";
import { ModalNormalizar } from "./ModalNormalizar";
import estilos from "./Produtos.module.css";

type Aba = "sugestoes" | "canonicos" | "descricoes" | "vocabulario";

const ABAS_STATUS: { valor: StatusRevisao | "todos"; rotulo: string }[] = [
  { valor: "todos", rotulo: "Todos" },
  { valor: "pendente", rotulo: "Pendentes" },
  { valor: "confirmado", rotulo: "Aprovados" },
  { valor: "rejeitado", rotulo: "Rejeitados" },
];

const STATUS_PARA_BADGE: Record<StatusRevisao, StatusBadge> = {
  pendente: "pendente",
  confirmado: "sucesso",
  rejeitado: "erro",
};

const STATUS_PARA_ROTULO: Record<StatusRevisao, string> = {
  pendente: "Pendente",
  confirmado: "Aprovado",
  rejeitado: "Rejeitado",
};

const ORIGENS_FILTRO: { valor: OrigemSugestao | ""; rotulo: string }[] = [
  { valor: "", rotulo: "Todas as origens" },
  { valor: "regra", rotulo: "Regra" },
  { valor: "ia", rotulo: "IA" },
];

const LIMITE_SUGESTOES = 20;
const LIMITE_CANONICOS = 10;
const LIMITE_DESCRICOES = 20;

// Estados do Celery em que a task não muda mais.
const ESTADOS_FINAIS = new Set(["SUCCESS", "FAILURE", "REVOKED"]);

// Consultas seguidas com a trava fora desta task (e status não final) até
// considerar a task morta. Uma só não basta: ao terminar, a task solta a
// trava um instante antes de o Celery gravar o resultado.
const CONSULTAS_ATE_TASK_PERDIDA = 3;

export function Produtos() {
  const [aba, setAba] = useState<Aba>("sugestoes");
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const queryClient = useQueryClient();
  const { notificar } = useToast();
  const [taskId, setTaskId] = useState<string | null>(null);
  const [modalNormalizarAberto, setModalNormalizarAberto] = useState(false);

  // Tasks já encerradas nesta tela -- nunca readotadas (nem pelo
  // em-andamento, nem pelo 409), para não repetir o toast de conclusão.
  const tasksEncerradas = useRef(new Set<string>());
  const consultasSemTrava = useRef(0);

  const acompanhar = useCallback((id: string) => {
    if (tasksEncerradas.current.has(id)) return false;
    consultasSemTrava.current = 0;
    setTaskId(id);
    return true;
  }, []);

  // Retoma o acompanhamento de uma normalização já em andamento no caso
  // (página recarregada no meio, ou disparada em outra aba) -- sem isso o
  // botão voltaria a ficar habilitado com a task ainda rodando.
  const emAndamento = useQuery({
    queryKey: ["normalizacao-em-andamento", casoIdNumero],
    queryFn: () => normalizacaoEmAndamento(casoIdNumero),
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    const taskEmAndamento = emAndamento.data?.task_id;
    if (taskEmAndamento) acompanhar(taskEmAndamento);
  }, [emAndamento.data, acompanhar]);

  // Itens que a IA já tentou e não conseguiu sugerir: ficam fora do "Normalizar"
  // comum (para não gastar chamada à toa) até alguém pedir para tentar de novo.
  const semSugestao = useQuery({
    queryKey: ["itens-sem-sugestao", casoIdNumero],
    queryFn: () => contarItensSemSugestao(casoIdNumero),
  });
  const itensSemSugestao = semSugestao.data?.itens_marcados_sem_sugestao ?? 0;

  const normalizar = useMutation({
    // `nomes`: filtro por nome escolhido no modal (ausente = todos os pendentes).
    mutationFn: ({ repetirSemSugestao, nomes }: { repetirSemSugestao: boolean; nomes?: string[] }) =>
      dispararNormalizacao(casoIdNumero, repetirSemSugestao, nomes),
    onSuccess: (resposta) => {
      setModalNormalizarAberto(false);
      acompanhar(resposta.task_id);
      notificar("Normalização disparada em segundo plano.");
    },
    onError: async (erro) => {
      // 422 (nome inválido): o modal fica aberto para o usuário corrigir.
      if (!(erro instanceof ErroApi && erro.status === 422)) setModalNormalizarAberto(false);
      // 409: já existe normalização em andamento no caso (trava por caso no
      // backend) -- em vez de só mostrar o erro, passa a acompanhar aquela.
      if (erro instanceof ErroApi && erro.status === 409) {
        try {
          const { task_id: taskEmAndamento } = await normalizacaoEmAndamento(casoIdNumero);
          if (taskEmAndamento && acompanhar(taskEmAndamento)) {
            notificar("Já existe uma normalização em andamento para este caso. Acompanhando o progresso.");
            return;
          }
        } catch {
          /* cai na mensagem de erro abaixo */
        }
      }
      notificar(erro instanceof ErroApi ? erro.message : "Erro ao disparar normalização.", "erro");
    },
  });

  const statusTask = useQuery({
    queryKey: ["normalizacao-status", taskId],
    queryFn: () => statusNormalizacao(taskId as string, casoIdNumero),
    enabled: taskId !== null,
    // Reconsulta sozinho enquanto a task não terminar (mesmo padrão do
    // progresso de upload em UploadXml.tsx).
    refetchInterval: (query) => {
      const dados = query.state.data;
      if (!dados || !ESTADOS_FINAIS.has(dados.status)) return 1500;
      return false;
    },
  });

  // dataUpdatedAt nas dependências: consultas seguidas com a mesma resposta
  // mantêm a mesma referência de `data` (structural sharing), e a contagem
  // de consultas sem trava precisa avançar mesmo assim.
  useEffect(() => {
    const dados = statusTask.data;
    if (!dados || taskId === null || dados.task_id !== taskId) return;

    const resultado = dados.resultado;
    if (!ESTADOS_FINAIS.has(dados.status)) {
      consultasSemTrava.current = dados.ativa === false ? consultasSemTrava.current + 1 : 0;
      if (consultasSemTrava.current < CONSULTAS_ATE_TASK_PERDIDA) return;
      notificar(
        "A normalização parou sem concluir (o processamento foi interrompido no servidor). " +
          'Os lotes já processados foram salvos; clique em "Normalizar produtos pendentes" para continuar.',
        "erro"
      );
    } else if (resultado?.status === "falha_lote") {
      const salvos = resultado.lotes_salvos ?? 0;
      notificar(
        `Normalização interrompida no lote ${resultado.lote_com_falha} de ${resultado.total_lotes}: ` +
          `${resultado.motivo ?? "motivo desconhecido"}. ` +
          (salvos > 0
            ? `${salvos} lote(s) já foram salvos; clique em "Normalizar produtos pendentes" para continuar de onde parou.`
            : 'Nenhum lote foi salvo; clique em "Normalizar produtos pendentes" para tentar de novo.'),
        "erro"
      );
    } else if (
      dados.status !== "SUCCESS" ||
      resultado?.status === "erro_inesperado" ||
      resultado?.status === "ja_em_andamento" ||
      resultado?.status === "falha_filtro"
    ) {
      notificar(`Falha na normalização: ${resultado?.motivo ?? "motivo desconhecido"}`, "erro");
    } else {
      const sugestoesCriadas = resultado?.sugestoes_criadas ?? 0;
      const sugestoesRegra = resultado?.sugestoes_regra ?? 0;
      const marcados = resultado?.itens_marcados_sem_sugestao ?? 0;
      const comFiltro = resultado?.itens_aprovados_filtro !== undefined;
      const aprovados = resultado?.itens_aprovados_filtro ?? 0;
      const retidos = resultado?.itens_retidos_filtro ?? 0;
      notificar(
        (sugestoesCriadas > 0 || sugestoesRegra > 0
          ? `Normalização concluída: ${sugestoesCriadas + sugestoesRegra} sugestão(ões) criada(s) para revisão` +
            (sugestoesRegra > 0 ? `, ${sugestoesRegra} delas por regra, sem chamada à IA.` : ".")
          : comFiltro && aprovados === 0
            ? "Normalização concluída: nenhum item pendente parecido com os produtos informados."
            : "Normalização concluída: nenhum item pendente encontrado.") +
          (comFiltro && retidos > 0
            ? ` ${retidos} item(ns) retido(s) pelo filtro por nome continua(m) pendente(s).`
            : "") +
          (marcados > 0
            ? ` ${marcados} item(ns) sem sugestão da IA (sem resposta ou descartados por marca) ficaram marcados e não voltam no próximo "Normalizar"; use o botão "Tentar de novo os itens sem sugestão" para tentar de novo.`
            : "")
      );
    }

    // Invalida também nas falhas: os lotes anteriores já foram salvos.
    queryClient.invalidateQueries({ queryKey: ["sugestoes", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["itens-sem-sugestao", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["agente-metricas", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["vocabulario", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["canonicos-categorias", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["canonicos-busca", casoIdNumero] });
    queryClient.invalidateQueries({ queryKey: ["canonicos-tabela", casoIdNumero] });
    // Sem isso, voltar a esta tela serviria do cache o task_id já terminado
    // e o toast de conclusão apareceria de novo.
    queryClient.removeQueries({ queryKey: ["normalizacao-em-andamento", casoIdNumero] });
    tasksEncerradas.current.add(taskId);
    setTaskId(null);
  }, [statusTask.data, statusTask.dataUpdatedAt, taskId, queryClient, casoIdNumero, notificar]);

  const normalizando =
    normalizar.isPending || (taskId !== null && !(statusTask.data && ESTADOS_FINAIS.has(statusTask.data.status)));
  const progresso = statusTask.data?.progresso;
  const rotuloNormalizando =
    progresso && progresso.total_lotes > 0
      ? `Normalizando lote ${Math.min(progresso.lotes_salvos + 1, progresso.total_lotes)} de ${progresso.total_lotes}...`
      : "Normalizando...";

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <div className={estilos.cabecalhoTextos}>
          <h1 className={estilos.titulo}>Normalização de Produtos</h1>
          <p className={estilos.subtitulo}>
            Revise as sugestões geradas pela IA a partir das notas fiscais importadas
          </p>
        </div>
        <div className={estilos.acoesCabecalho}>
          {itensSemSugestao > 0 && (
            <Botao
              variante="secundario"
              onClick={() => normalizar.mutate({ repetirSemSugestao: true })}
              disabled={normalizando}
              title="Reenvia à IA os itens que ela já tentou e não conseguiu sugerir (nova chamada paga)"
            >
              {`Tentar de novo os itens sem sugestão (${itensSemSugestao})`}
            </Botao>
          )}
          <Botao onClick={() => setModalNormalizarAberto(true)} disabled={normalizando}>
            {normalizando ? rotuloNormalizando : "Normalizar produtos pendentes"}
          </Botao>
        </div>
      </div>

      {/* Montado só quando aberto: cada abertura começa limpa, sem "todos"
          marcado nem lista de uma execução anterior. */}
      {modalNormalizarAberto && (
        <ModalNormalizar
          aberto
          enviando={normalizar.isPending}
          onFechar={() => setModalNormalizarAberto(false)}
          onNormalizar={(nomes) => normalizar.mutate({ repetirSemSugestao: false, nomes: nomes ?? undefined })}
        />
      )}

      <CardAgente />

      <div className={estilos.tabs}>
        <button
          type="button"
          className={`${estilos.tab} ${aba === "sugestoes" ? estilos.tabAtiva : ""}`}
          onClick={() => setAba("sugestoes")}
        >
          Sugestões da IA
        </button>
        <button
          type="button"
          className={`${estilos.tab} ${aba === "canonicos" ? estilos.tabAtiva : ""}`}
          onClick={() => setAba("canonicos")}
        >
          Produtos Canônicos
        </button>
        <button
          type="button"
          className={`${estilos.tab} ${aba === "descricoes" ? estilos.tabAtiva : ""}`}
          onClick={() => setAba("descricoes")}
        >
          Itens por descrição
        </button>
        <button
          type="button"
          className={`${estilos.tab} ${aba === "vocabulario" ? estilos.tabAtiva : ""}`}
          onClick={() => setAba("vocabulario")}
        >
          Vocabulário
        </button>
      </div>

      {aba === "sugestoes" ? (
        <AbaSugestoes />
      ) : aba === "canonicos" ? (
        <AbaCanonicos />
      ) : aba === "vocabulario" ? (
        <AbaVocabulario />
      ) : (
        <AbaDescricoes />
      )}

      {normalizando && (
        <div className={estilos.avisoNormalizando} role="status">
          <span className={estilos.spinner} />
          <span>
            Normalizando itens, isso pode demorar um pouco...
            {progresso?.itens_aprovados_filtro !== undefined &&
              ` Filtro por nome: ${progresso.itens_aprovados_filtro} item(ns) parecido(s) com os produtos informados seguem para a normalização, e ${progresso.itens_retidos_filtro ?? 0} ficam retido(s), continuando pendentes.`}
            {(progresso?.itens_marcados_sem_sugestao ?? 0) > 0 &&
              ` ${progresso?.itens_marcados_sem_sugestao} itens sem sugestão da IA ficam marcados e não voltam no próximo "Normalizar"; use o botão para tentar de novo.`}
          </span>
        </div>
      )}
    </div>
  );
}

/** Toda ação de revisão devolve HTTP 200 mesmo em erro -- só o campo "status" do corpo diz o que houve. */
function traduzirResultadoUnitario(resultado: ResultadoRevisao, mensagemSucesso: string): [boolean, string] {
  if (resultado.status === "erro") {
    return [false, `Falha ao processar sugestão: ${resultado.motivo ?? "motivo desconhecido"}`];
  }
  return [true, mensagemSucesso];
}

function AbaSugestoes() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const queryClient = useQueryClient();
  const { notificar } = useToast();

  const [statusFiltro, setStatusFiltro] = useState<StatusRevisao | "todos">("pendente");
  const [categoriaFiltro, setCategoriaFiltro] = useState("");
  const [fornecedorFiltro, setFornecedorFiltro] = useState("");
  const [origemFiltro, setOrigemFiltro] = useState<OrigemSugestao | "">("");
  const [buscaDigitada, setBuscaDigitada] = useState("");
  const [busca, setBusca] = useState("");
  const [offset, setOffset] = useState(0);
  const [selecionados, setSelecionados] = useState<Set<number>>(new Set());
  const [corrigindo, setCorrigindo] = useState<SugestaoNormalizacao | null>(null);

  useEffect(() => {
    const temporizador = setTimeout(() => setBusca(buscaDigitada), 400);
    return () => clearTimeout(temporizador);
  }, [buscaDigitada]);

  const categorias = useCategoriasDoCaso(casoIdNumero).data ?? [];

  const sugestoes = useQuery({
    queryKey: ["sugestoes", casoIdNumero, statusFiltro, categoriaFiltro, fornecedorFiltro, origemFiltro, busca, offset],
    queryFn: () =>
      listarSugestoes({
        clienteCasoId: casoIdNumero,
        status: statusFiltro,
        categoria: categoriaFiltro || undefined,
        fornecedor: fornecedorFiltro || undefined,
        busca: busca || undefined,
        origem: origemFiltro || undefined,
        limit: LIMITE_SUGESTOES,
        offset,
      }),
  });

  const totalFiltro = sugestoes.data?.total ?? null;

  function resetarPagina() {
    setOffset(0);
    setSelecionados(new Set());
  }

  function alternarSelecao(id: number) {
    setSelecionados((atual) => {
      const novo = new Set(atual);
      if (novo.has(id)) novo.delete(id);
      else novo.add(id);
      return novo;
    });
  }

  const idsPendentesPagina = useMemo(
    () => (sugestoes.data?.itens ?? []).filter((s) => s.status === "pendente").map((s) => s.id),
    [sugestoes.data]
  );

  function selecionarTodos() {
    setSelecionados(new Set(idsPendentesPagina));
  }

  async function invalidarSugestoes() {
    await queryClient.invalidateQueries({ queryKey: ["sugestoes", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["itens-sem-sugestao", casoIdNumero] });
    // Revisar muda o acerto do card e pode gerar regras propostas (gancho do agente, depois do commit).
    await queryClient.invalidateQueries({ queryKey: ["agente-metricas", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["vocabulario", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["canonicos-categorias", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["canonicos-busca", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["canonicos-tabela", casoIdNumero] });
  }

  function removerDaSelecao(id: number) {
    setSelecionados((atual) => {
      if (!atual.has(id)) return atual;
      const novo = new Set(atual);
      novo.delete(id);
      return novo;
    });
  }

  /**
   * Se as `quantidade` linhas que saem da lista eram todas as desta página
   * (a última, com offset > 0), volta uma página: senão a tabela ficaria vazia,
   * além do total. Só vale quando o filtro de status faz a linha sair da lista.
   */
  function voltarPaginaSeEsvaziou(quantidade: number, novoStatus: StatusRevisao) {
    const saiuDaLista = statusFiltro !== "todos" && statusFiltro !== novoStatus;
    const naPagina = sugestoes.data?.itens.length ?? 0;
    if (saiuDaLista && offset > 0 && quantidade >= naPagina) {
      setOffset(Math.max(0, offset - LIMITE_SUGESTOES));
    }
  }

  async function confirmarUnitario(sugestaoId: number) {
    try {
      const resultado = await confirmarSugestao(sugestaoId);
      const [ok, mensagem] = traduzirResultadoUnitario(resultado, "Sugestão aprovada com sucesso.");
      notificar(mensagem, ok ? "sucesso" : "erro");
      removerDaSelecao(sugestaoId);
      if (ok) voltarPaginaSeEsvaziou(1, "confirmado");
      await invalidarSugestoes();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    }
  }

  async function rejeitarUnitario(sugestaoId: number) {
    try {
      const resultado = await rejeitarSugestao(sugestaoId);
      const [ok, mensagem] = traduzirResultadoUnitario(resultado, "Sugestão rejeitada com sucesso.");
      notificar(mensagem, ok ? "sucesso" : "erro");
      removerDaSelecao(sugestaoId);
      if (ok) voltarPaginaSeEsvaziou(1, "rejeitado");
      await invalidarSugestoes();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    }
  }

  async function executarLote(acao: "confirmar" | "rejeitar") {
    // Só ids ainda pendentes nesta página: a seleção pode ter ficado obsoleta.
    const pendentes = new Set(idsPendentesPagina);
    const ids = Array.from(selecionados).filter((id) => pendentes.has(id));
    if (ids.length === 0) {
      setSelecionados(new Set());
      return;
    }
    try {
      const resultado = await (acao === "confirmar" ? confirmarSugestoesLote(ids) : rejeitarSugestoesLote(ids));
      const falhas = resultado.resultados.filter((r) => r.status === "erro");
      const sucesso = resultado.resultados.length - falhas.length;
      if (sucesso) {
        notificar(
          `${sucesso} sugestão(ões) ${acao === "confirmar" ? "aprovada(s)" : "rejeitada(s)"} com sucesso.`,
          "sucesso"
        );
      }
      falhas.forEach((falha) =>
        notificar(`Sugestão ${falha.sugestao_id ?? "?"}: ${falha.motivo ?? "motivo desconhecido"}`, "erro")
      );
      setSelecionados(new Set());
      if (sucesso) voltarPaginaSeEsvaziou(sucesso, acao === "confirmar" ? "confirmado" : "rejeitado");
      await invalidarSugestoes();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    }
  }

  const colunas: ColunaTabela<SugestaoNormalizacao>[] = [
    {
      chave: "selecao",
      titulo: "",
      largura: "32px",
      renderizar: (sugestao) => (
        <input
          type="checkbox"
          checked={selecionados.has(sugestao.id)}
          disabled={sugestao.status !== "pendente"}
          onChange={() => alternarSelecao(sugestao.id)}
          aria-label={`Selecionar sugestão ${sugestao.id}`}
        />
      ),
    },
    {
      chave: "descricao_original",
      titulo: "Produto Original (NF-e)",
      renderizar: (sugestao) => sugestao.descricao_original,
    },
    {
      chave: "nome_canonico",
      titulo: "Sugestão",
      renderizar: (sugestao) => (
        <>
          <span className={estilos.pilula}>{sugestao.nome_canonico}</span>
          <span
            className={`${estilos.seloOrigem} ${sugestao.origem === "regra" ? estilos.seloRegra : estilos.seloIa}`}
            title={sugestao.origem === "regra" ? "Sugerida por regra, sem chamada à IA" : "Sugerida pela IA"}
          >
            {sugestao.origem === "regra" ? "Regra" : "IA"}
          </span>
          {sugestao.origem === "regra" && sugestao.motivo_triagem && (
            <div className={estilos.textoVinculado}>{sugestao.motivo_triagem}</div>
          )}
          {sugestao.nome_canonico_vinculado && sugestao.nome_canonico_vinculado !== sugestao.nome_canonico && (
            <div className={estilos.textoVinculado}>Vinculado: {sugestao.nome_canonico_vinculado}</div>
          )}
        </>
      ),
    },
    {
      chave: "categoria",
      titulo: "Categoria",
      renderizar: (sugestao) =>
        sugestao.categoria ? <span className={estilos.pilulaCategoria}>{sugestao.categoria}</span> : "-",
    },
    {
      chave: "status",
      titulo: "Status",
      renderizar: (sugestao) => (
        <Badge status={STATUS_PARA_BADGE[sugestao.status]} rotulo={STATUS_PARA_ROTULO[sugestao.status]} />
      ),
    },
    {
      chave: "acoes",
      titulo: "Ações",
      renderizar: (sugestao) => {
        if (sugestao.status !== "pendente") {
          return (
            <button
              type="button"
              className={estilos.acaoEscolher}
              title="Escolher outro produto canônico"
              onClick={() => setCorrigindo(sugestao)}
            >
              ✎ Escolher produto
            </button>
          );
        }
        return (
          <div className={estilos.acoes}>
            <button
              type="button"
              className={estilos.acaoSucesso}
              title="Aprovar sugestão"
              onClick={() => confirmarUnitario(sugestao.id)}
            >
              ✓
            </button>
            <button
              type="button"
              className={estilos.acaoErro}
              title="Rejeitar sugestão"
              onClick={() => rejeitarUnitario(sugestao.id)}
            >
              ✕
            </button>
            <button
              type="button"
              className={estilos.acaoNeutra}
              title="Escolher outro produto canônico"
              onClick={() => setCorrigindo(sugestao)}
            >
              ✎
            </button>
          </div>
        );
      },
    },
  ];

  return (
    <>
      <div className={estilos.barraFiltros}>
        {ABAS_STATUS.map((item) => (
          <button
            key={item.valor}
            type="button"
            className={`${estilos.filtroStatus} ${statusFiltro === item.valor ? estilos.filtroStatusAtivo : ""}`}
            onClick={() => {
              setStatusFiltro(item.valor);
              resetarPagina();
            }}
          >
            {item.rotulo}
          </button>
        ))}

        <select
          className={estilos.selectNativo}
          value={categoriaFiltro}
          onChange={(evento) => {
            setCategoriaFiltro(evento.target.value);
            resetarPagina();
          }}
          aria-label="Filtrar por categoria"
        >
          <option value="">Categoria</option>
          {categorias.map((categoria) => (
            <option key={categoria} value={categoria}>
              {categoria}
            </option>
          ))}
        </select>

        <select
          className={estilos.selectNativo}
          value={origemFiltro}
          onChange={(evento) => {
            setOrigemFiltro(evento.target.value as OrigemSugestao | "");
            resetarPagina();
          }}
          aria-label="Filtrar por origem"
        >
          {ORIGENS_FILTRO.map((item) => (
            <option key={item.valor} value={item.valor}>
              {item.rotulo}
            </option>
          ))}
        </select>

        <input
          type="text"
          className={estilos.campoFiltro}
          placeholder="Fornecedor"
          value={fornecedorFiltro}
          onChange={(evento) => {
            setFornecedorFiltro(evento.target.value);
            resetarPagina();
          }}
        />

        <input
          type="search"
          className={estilos.campoBusca}
          placeholder="Buscar produto..."
          value={buscaDigitada}
          onChange={(evento) => {
            setBuscaDigitada(evento.target.value);
            resetarPagina();
          }}
        />
      </div>

      <div className={estilos.barraLote}>
        <span className={estilos.quantidadeFiltro} role="status">
          {totalFiltro === null ? "-" : `${totalFiltro} ${totalFiltro === 1 ? "item" : "itens"}`}
        </span>
        <span className={estilos.contadorSelecionados}>{selecionados.size} selecionado(s)</span>
        <Botao
          variante="secundario"
          disabled={idsPendentesPagina.length === 0}
          onClick={selecionarTodos}
        >
          Selecionar todos
        </Botao>
        <Botao variante="secundario" disabled={selecionados.size === 0} onClick={() => executarLote("rejeitar")}>
          Rejeitar selecionados
        </Botao>
        <Botao disabled={selecionados.size === 0} onClick={() => executarLote("confirmar")}>
          Aprovar selecionados
        </Botao>
      </div>

      <Card>
        <Tabela
          colunas={colunas}
          linhas={sugestoes.data?.itens ?? []}
          chaveLinha={(linha) => linha.id}
          vazio="Nenhuma sugestão encontrada com esses filtros."
        />
        {sugestoes.data && (
          <Paginacao offset={offset} limite={LIMITE_SUGESTOES} total={sugestoes.data.total} onMudar={setOffset} />
        )}
      </Card>

      {corrigindo && (
        <ModalCorrigirSugestao
          sugestao={corrigindo}
          casoId={casoIdNumero}
          onFechar={() => setCorrigindo(null)}
          onSalvo={async () => {
            removerDaSelecao(corrigindo.id);
            voltarPaginaSeEsvaziou(1, "confirmado");
            setCorrigindo(null);
            await invalidarSugestoes();
          }}
        />
      )}
    </>
  );
}

interface ModalCorrigirSugestaoProps {
  sugestao: SugestaoNormalizacao;
  casoId: number;
  onFechar: () => void;
  onSalvo: () => void;
}

function ModalCorrigirSugestao({ sugestao, casoId, onFechar, onSalvo }: ModalCorrigirSugestaoProps) {
  const { notificar } = useToast();

  // Só a sugestão pendente abre no sugerido pela IA. Nas demais (rejeitada ou
  // já aprovada/corrigida), abre no canônico vinculado ao item, se houver.
  const pendente = sugestao.status === "pendente";
  const idInicial = pendente ? sugestao.produto_canonico_sugerido_id : sugestao.produto_canonico_vinculado_id;
  const nomeInicial = pendente ? sugestao.nome_canonico : sugestao.nome_canonico_vinculado;

  async function handleConfirmar(produtoCanonicoId: number) {
    try {
      const resultado = await corrigirSugestao(sugestao.id, produtoCanonicoId);
      const [ok, mensagem] = traduzirResultadoUnitario(resultado, "Sugestão corrigida com sucesso.");
      notificar(mensagem, ok ? "sucesso" : "erro");
      if (ok) onSalvo();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    }
  }

  return (
    <SeletorProdutoCanonico
      casoId={casoId}
      titulo="Escolher produto canônico"
      contexto={
        <>
          <div className={estilos.contextoCampo}>
            <span className={estilos.contextoRotulo}>PRODUTO ORIGINAL (NF-E)</span>
            <span>{sugestao.descricao_original}</span>
          </div>
          <div className={estilos.contextoCampo}>
            <span className={estilos.contextoRotulo}>SUGESTÃO DA IA</span>
            <span className={estilos.pilula}>{sugestao.nome_canonico}</span>
          </div>
          <div className={estilos.contextoCampo}>
            <span className={estilos.contextoRotulo}>STATUS</span>
            <Badge status={STATUS_PARA_BADGE[sugestao.status]} rotulo={STATUS_PARA_ROTULO[sugestao.status]} />
          </div>
          <div className={estilos.contextoCampo}>
            <span className={estilos.contextoRotulo}>FORNECEDOR</span>
            <span>{sugestao.fornecedor ?? "-"}</span>
          </div>
        </>
      }
      idDestacado={sugestao.produto_canonico_sugerido_id}
      idInicial={idInicial ?? undefined}
      nomeInicial={nomeInicial ?? undefined}
      rotuloConfirmar="Confirmar escolha"
      onConfirmar={handleConfirmar}
      onFechar={onFechar}
    />
  );
}

function AbaCanonicos() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { notificar } = useToast();

  const [categoriaFiltro, setCategoriaFiltro] = useState("");
  const [buscaDigitada, setBuscaDigitada] = useState("");
  const [busca, setBusca] = useState("");
  const [offset, setOffset] = useState(0);
  const [editando, setEditando] = useState<ProdutoCanonico | null>(null);
  const [transferindo, setTransferindo] = useState<ProdutoCanonico | null>(null);

  useEffect(() => {
    const temporizador = setTimeout(() => setBusca(buscaDigitada), 400);
    return () => clearTimeout(temporizador);
  }, [buscaDigitada]);

  const categorias = useCategoriasDoCaso(casoIdNumero).data ?? [];

  const canonicos = useQuery({
    queryKey: ["canonicos-tabela", casoIdNumero, categoriaFiltro, busca, offset],
    queryFn: () =>
      listarCanonicos({
        clienteCasoId: casoIdNumero,
        categoria: categoriaFiltro || undefined,
        busca: busca || undefined,
        limit: LIMITE_CANONICOS,
        offset,
      }),
  });

  const colunas: ColunaTabela<ProdutoCanonico>[] = [
    {
      chave: "nome_canonico",
      titulo: "Nome Canônico",
      renderizar: (canonico) => <span className={estilos.pilula}>{canonico.nome_canonico}</span>,
    },
    {
      chave: "categoria",
      titulo: "Categoria",
      renderizar: (canonico) =>
        canonico.categoria ? <span className={estilos.pilulaCategoria}>{canonico.categoria}</span> : "-",
    },
    {
      chave: "unidade_contagem",
      titulo: "Unidade de contagem",
      renderizar: (canonico) => canonico.unidade_contagem ?? "KG",
    },
    {
      chave: "itens_vinculados_count",
      titulo: "Itens Vinculados",
      renderizar: (canonico) => `${canonico.itens_vinculados_count} ${canonico.itens_vinculados_count === 1 ? "item" : "itens"}`,
    },
    {
      chave: "acoes",
      titulo: "Ações",
      renderizar: (canonico) => (
        <div className={estilos.acoes}>
          <button
            type="button"
            className={estilos.acaoNeutra}
            title="Editar produto canônico"
            onClick={() => setEditando(canonico)}
          >
            ✎
          </button>
          <button
            type="button"
            className={estilos.acaoNeutra}
            title="Transferir para outro produto canônico"
            onClick={() => setTransferindo(canonico)}
          >
            ⇄
          </button>
          <button
            type="button"
            className={estilos.acaoNeutra}
            title="Ver itens vinculados"
            onClick={() => navigate(`/casos/${casoIdNumero}/produtos/canonicos/${canonico.id}`)}
          >
            ☰
          </button>
        </div>
      ),
    },
  ];

  return (
    <>
      <div className={estilos.barraFiltrosCanonicos}>
        <select
          className={estilos.selectNativo}
          value={categoriaFiltro}
          onChange={(evento) => {
            setCategoriaFiltro(evento.target.value);
            setOffset(0);
          }}
          aria-label="Filtrar por categoria"
        >
          <option value="">Categoria</option>
          {categorias.map((categoria) => (
            <option key={categoria} value={categoria}>
              {categoria}
            </option>
          ))}
        </select>

        <input
          type="search"
          className={estilos.campoBusca}
          placeholder="Buscar produto canônico..."
          value={buscaDigitada}
          onChange={(evento) => {
            setBuscaDigitada(evento.target.value);
            setOffset(0);
          }}
        />
      </div>

      <Card>
        <Tabela
          colunas={colunas}
          linhas={canonicos.data?.itens ?? []}
          chaveLinha={(linha) => linha.id}
          vazio="Nenhum produto canônico cadastrado neste caso ainda."
        />
        {canonicos.data && (
          <Paginacao offset={offset} limite={LIMITE_CANONICOS} total={canonicos.data.total} onMudar={setOffset} />
        )}
      </Card>

      {editando && (
        <ModalEditarCanonico
          canonico={editando}
          categorias={categorias}
          onFechar={() => setEditando(null)}
          onSalvo={async () => {
            setEditando(null);
            await queryClient.invalidateQueries({ queryKey: ["canonicos-tabela", casoIdNumero] });
            await queryClient.invalidateQueries({ queryKey: ["canonicos-categorias", casoIdNumero] });
            await queryClient.invalidateQueries({ queryKey: ["canonicos-busca", casoIdNumero] });
            notificar("Produto canônico atualizado com sucesso.", "sucesso");
          }}
        />
      )}

      {transferindo && (
        <ModalTransferirCanonico
          origem={transferindo}
          casoId={casoIdNumero}
          onFechar={() => setTransferindo(null)}
          onTransferido={async (nomeDestino, itensMovidos) => {
            // A origem some da lista. Se ela era a única linha desta página
            // (a última), o offset ficaria além do total e a tabela
            // apareceria vazia com só "Página anterior" habilitado.
            const eraUnicaDaPagina = (canonicos.data?.itens.length ?? 0) === 1;
            setTransferindo(null);
            if (eraUnicaDaPagina && offset > 0) setOffset(Math.max(0, offset - LIMITE_CANONICOS));
            await queryClient.invalidateQueries({ queryKey: ["canonicos-tabela", casoIdNumero] });
            await queryClient.invalidateQueries({ queryKey: ["canonicos-categorias", casoIdNumero] });
            await queryClient.invalidateQueries({ queryKey: ["canonicos-busca", casoIdNumero] });
            await queryClient.invalidateQueries({ queryKey: ["itens-vinculados"] });
            notificar(
              `Produto transferido para "${nomeDestino}": ${itensMovidos} ${
                itensMovidos === 1 ? "item movido" : "itens movidos"
              }.`,
              "sucesso"
            );
          }}
        />
      )}
    </>
  );
}

interface ModalEditarCanonicoProps {
  canonico: ProdutoCanonico;
  categorias: string[];
  onFechar: () => void;
  onSalvo: () => void;
}

const UNIDADES_CONTAGEM = [
  { valor: "KG", rotulo: "KG (quilos)" },
  { valor: "PCT", rotulo: "PCT (pacotes)" },
  { valor: "UN", rotulo: "UN (unidades)" },
  { valor: "CX", rotulo: "CX (caixas)" },
];

function ModalEditarCanonico({ canonico, categorias, onFechar, onSalvo }: ModalEditarCanonicoProps) {
  const { notificar } = useToast();
  const { usuario } = useAuth();
  const ehAdmin = ehAdministrador(usuario?.role);
  const [nome, setNome] = useState(canonico.nome_canonico);
  const [categoria, setCategoria] = useState(canonico.categoria ?? "");
  const unidadeAtual = canonico.unidade_contagem ?? "KG";
  const [unidade, setUnidade] = useState(unidadeAtual);
  const [confirmandoUnidade, setConfirmandoUnidade] = useState(false);
  const [salvando, setSalvando] = useState(false);
  const unidadeMudou = ehAdmin && unidade !== unidadeAtual;

  async function handleSubmit(evento: FormEvent) {
    evento.preventDefault();
    // Trocar a unidade recalcula a contagem do caso inteiro: pede confirmação antes.
    if (unidadeMudou && !confirmandoUnidade) {
      setConfirmandoUnidade(true);
      return;
    }
    setSalvando(true);
    try {
      await editarCanonico(canonico.id, {
        nomeCanonico: nome.trim(),
        categoria: categoria.trim(),
        unidadeContagem: unidadeMudou ? unidade : undefined,
      });
      if (unidadeMudou) {
        notificar("Unidade de contagem alterada. O recálculo da contagem do caso foi enfileirado.", "sucesso");
      }
      onSalvo();
    } catch (excecao) {
      setConfirmandoUnidade(false);
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setSalvando(false);
    }
  }

  return (
    <Modal aberto onFechar={onFechar} titulo="Editar produto canônico">
      <form onSubmit={handleSubmit} className={estilos.formModal}>
        <CampoTexto
          rotulo="Nome canônico"
          value={nome}
          onChange={(evento) => setNome(evento.target.value)}
          required
        />
        <SeletorCategoria rotulo="Categoria" valor={categoria} categoriasExistentes={categorias} onMudar={setCategoria} />
        <div className={estilos.grupoCampo}>
          <label htmlFor="unidade-contagem">Unidade de contagem</label>
          <select
            id="unidade-contagem"
            className={estilos.selectNativo}
            value={unidade}
            disabled={!ehAdmin}
            title={ehAdmin ? undefined : "Só administradores alteram a unidade de contagem."}
            onChange={(evento) => {
              setUnidade(evento.target.value);
              setConfirmandoUnidade(false);
            }}
          >
            {UNIDADES_CONTAGEM.map((opcao) => (
              <option key={opcao.valor} value={opcao.valor}>
                {opcao.rotulo}
              </option>
            ))}
          </select>
        </div>
        <p className={estilos.avisoModal}>
          Alterar o nome ou a categoria afeta a exibição em todos os itens já vinculados a este produto.
        </p>
        {confirmandoUnidade && (
          <p className={estilos.avisoModal} role="alert">
            Trocar a unidade de contagem de {unidadeAtual} para {unidade} recalcula a contagem de todo o caso: itens que
            hoje entram em {unidadeAtual} podem ir para a fila de normalização de quantidade. Clique em Confirmar para
            seguir.
          </p>
        )}
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao type="submit" disabled={salvando}>
            {salvando ? "Salvando..." : confirmandoUnidade ? "Confirmar e recalcular" : "Salvar alterações"}
          </Botao>
        </div>
      </form>
    </Modal>
  );
}

interface ModalTransferirCanonicoProps {
  origem: ProdutoCanonico;
  casoId: number;
  onFechar: () => void;
  onTransferido: (nomeDestino: string, itensMovidos: number) => void;
}

/**
 * Absorve o canônico da linha (origem) em outro do mesmo caso. Operação
 * irreversível -- por isso não há seleção inicial (escolha explícita) e o
 * botão de confirmar só habilita depois da escolha.
 */
function ModalTransferirCanonico({ origem, casoId, onFechar, onTransferido }: ModalTransferirCanonicoProps) {
  const { notificar } = useToast();

  async function handleConfirmar(destinoId: number) {
    try {
      const resultado = await transferirCanonico(origem.id, destinoId);
      onTransferido(resultado.nome_canonico, resultado.itens_movidos);
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    }
  }

  return (
    <SeletorProdutoCanonico
      casoId={casoId}
      titulo="Transferir produto canônico"
      contexto={
        <p className={estilos.avisoModal}>
          Os {origem.itens_vinculados_count}{" "}
          {origem.itens_vinculados_count === 1 ? "item vinculado" : "itens vinculados"} a &quot;
          {origem.nome_canonico}&quot; -- mais os itens de notas canceladas, que não entram nessa
          contagem -- passam a apontar para o produto escolhido, junto com as sugestões da IA que
          citavam esta origem. Em seguida, &quot;{origem.nome_canonico}&quot; é excluído. Esta ação
          não pode ser desfeita.
        </p>
      }
      idsExcluidos={[origem.id]}
      rotuloConfirmar="Transferir"
      onConfirmar={handleConfirmar}
      onFechar={onFechar}
    />
  );
}


function AbaDescricoes() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const navigate = useNavigate();
  const [buscaDigitada, setBuscaDigitada] = useState("");
  const [busca, setBusca] = useState("");
  const [semCanonico, setSemCanonico] = useState(false);
  const [tipo, setTipo] = useState<TipoNota | "">("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    const temporizador = setTimeout(() => {
      setBusca(buscaDigitada);
      setOffset(0);
    }, 400);
    return () => clearTimeout(temporizador);
  }, [buscaDigitada]);

  const descricoes = useQuery({
    queryKey: ["descricoes-tabela", casoIdNumero, busca, semCanonico, tipo, offset],
    queryFn: () => listarDescricoes({
      clienteCasoId: casoIdNumero,
      busca: busca || undefined,
      semCanonico,
      tipo: tipo || undefined,
      limit: LIMITE_DESCRICOES,
      offset,
    }),
  });

  const colunas: ColunaTabela<GrupoDescricao>[] = [
    { chave: "descricao_original", titulo: "Descrição original", renderizar: (grupo) => grupo.descricao_original },
    { chave: "marca", titulo: "Marca", renderizar: (grupo) => grupo.marca ?? "-" },
    {
      chave: "nome_canonico", titulo: "Canônico",
      renderizar: (grupo) => grupo.nome_canonico && grupo.produto_canonico_id !== null ? (
        <button
          type="button"
          className={estilos.acaoEscolher}
          onClick={() => navigate(`/casos/${casoIdNumero}/produtos/canonicos/${grupo.produto_canonico_id}`)}
        >
          {grupo.nome_canonico}
        </button>
      ) : "Sem canônico",
    },
    { chave: "itens", titulo: "Itens / Notas", renderizar: (grupo) => `${grupo.itens} / ${grupo.notas}` },
    {
      chave: "primeira_emissao", titulo: "Período",
      renderizar: (grupo) => grupo.primeira_emissao && grupo.ultima_emissao
        ? `${new Date(grupo.primeira_emissao).toLocaleDateString("pt-BR")} – ${new Date(grupo.ultima_emissao).toLocaleDateString("pt-BR")}`
        : "-",
    },
    { chave: "sugestoes_pendentes", titulo: "Sugestões pendentes", renderizar: (grupo) => grupo.sugestoes_pendentes },
    {
      chave: "contagem", titulo: "Contagem",
      renderizar: ({ contagem }) => [
        `entrou ${contagem.entrou}`, `fora ${contagem.fora}`,
        ...(contagem.devolucao_descontada > 0 ? [`devolução descontada ${contagem.devolucao_descontada}`] : []),
        ...(contagem.saiu > 0 ? [`saiu ${contagem.saiu}`] : []),
        ...(contagem.sem_calculo > 0 ? [`sem cálculo ${contagem.sem_calculo}`] : []),
      ].join(" · "),
    },
    {
      chave: "motivo_fora_mais_frequente", titulo: "Motivo mais frequente dos fora",
      renderizar: ({ motivo_fora_mais_frequente: motivo }) => motivo ? `${motivo.rotulo} (${motivo.itens})` : "-",
    },
  ];

  return (
    <>
      <div className={estilos.barraFiltrosCanonicos}>
        <input
          type="search"
          className={estilos.campoBusca}
          placeholder="Buscar descrição original..."
          aria-label="Buscar descrição original"
          maxLength={200}
          value={buscaDigitada}
          onChange={(evento) => { setBuscaDigitada(evento.target.value); setOffset(0); }}
        />
        <label>
          <input
            type="checkbox"
            checked={semCanonico}
            onChange={(evento) => { setSemCanonico(evento.target.checked); setOffset(0); }}
          /> Só sem canônico
        </label>
        <select
          className={estilos.selectNativo}
          aria-label="Filtrar por tipo de nota"
          value={tipo}
          onChange={(evento) => { setTipo(evento.target.value as TipoNota | ""); setOffset(0); }}
        >
          <option value="">Todos</option>
          <option value="entrada">Entrada</option>
          <option value="saida">Saída</option>
        </select>
      </div>
      {descricoes.isError && <p role="alert">{descricoes.error instanceof ErroApi ? descricoes.error.message : "Erro ao buscar descrições."}</p>}
      <Card>
        <Tabela
          colunas={colunas}
          linhas={descricoes.data?.itens ?? []}
          chaveLinha={(grupo) => JSON.stringify([grupo.descricao_original, grupo.marca, grupo.produto_canonico_id])}
          vazio={descricoes.isPending ? "Carregando descrições..." : "Nenhuma descrição encontrada."}
        />
        {descricoes.data && (
          <Paginacao offset={offset} limite={LIMITE_DESCRICOES} total={descricoes.data.total} onMudar={setOffset} />
        )}
      </Card>
    </>
  );
}
