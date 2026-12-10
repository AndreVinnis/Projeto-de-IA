import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { consultar } from "../../api/consulta";
import { exportarItensPorIds, LIMITE_IDS_EXPORTACAO, type FormatoExportacao } from "../../api/contagem";
import { baixarDanfes, baixarNotas, type FormatoDownload } from "../../api/notas";
import { ErroApi } from "../../api/cliente";
import type { EscolhaCanceladas, ResultadoConsulta } from "../../api/tipos";
import { Badge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { BarraSelecaoNotas, mensagemAusentes } from "../../componentes/BarraSelecaoNotas";
import { Card } from "../../componentes/Card";
import { useToast } from "../../componentes/Toast";
import estilos from "./Consulta.module.css";

/** Todas as colunas cujo primeiro valor não-nulo é numérico são alinhadas à direita, como no protótipo. */
function colunaENumerica(linhas: unknown[][], indiceColuna: number): boolean {
  for (const linha of linhas) {
    const valor = linha[indiceColuna];
    if (valor !== null && valor !== undefined) return typeof valor === "number";
  }
  return false;
}

function formatarCelula(valor: unknown): string {
  if (valor === null || valor === undefined) return "-";
  return String(valor);
}

// Mesmo teto do backend (LIMITE_DOWNLOAD_NOTAS em app/api/routes_notas.py).
const LIMITE_DOWNLOAD_NOTAS = 500;

const ITENS_POR_PAGINA = 30;
// Mesmo teto do backend (routes_consulta.TAMANHO_MAXIMO_PERGUNTA).
const TAMANHO_MAXIMO_PERGUNTA = 1000;

const ROTULO_CANCELADAS: Record<EscolhaCanceladas, string> = {
  excluir: "Sem canceladas",
  incluir: "Incluir canceladas",
  somente: "Só canceladas",
};

interface EstadoConsulta {
  pergunta: string;
  canceladas: EscolhaCanceladas;
  resultado: ResultadoConsulta | null;
  bloqueio: string | null;
  selecionadas: Set<number>;
  pagina: number;
}

// Vive no módulo (não no componente) para sobreviver à navegação entre telas.
// Some ao recarregar a página, de propósito: o resultado não é persistido.
const estadoSalvoPorCaso = new Map<number, EstadoConsulta>();

export function Consulta() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const { notificar } = useToast();
  const salvo = estadoSalvoPorCaso.get(casoIdNumero);

  const [pergunta, setPergunta] = useState(salvo?.pergunta ?? "");
  const [canceladas, setCanceladas] = useState<EscolhaCanceladas>(salvo?.canceladas ?? "excluir");
  const [consultando, setConsultando] = useState(false);
  const [resultado, setResultado] = useState<ResultadoConsulta | null>(salvo?.resultado ?? null);
  const [bloqueio, setBloqueio] = useState<string | null>(salvo?.bloqueio ?? null);
  const [selecionadas, setSelecionadas] = useState<Set<number>>(salvo?.selecionadas ?? new Set());
  const [baixando, setBaixando] = useState<FormatoDownload | null>(null);
  const [pagina, setPagina] = useState(salvo?.pagina ?? 0);
  const [exportandoItens, setExportandoItens] = useState<FormatoExportacao | null>(null);

  useEffect(() => {
    estadoSalvoPorCaso.set(casoIdNumero, { pergunta, canceladas, resultado, bloqueio, selecionadas, pagina });
  }, [casoIdNumero, pergunta, canceladas, resultado, bloqueio, selecionadas, pagina]);

  async function handleConsultar() {
    if (!pergunta.trim()) return;
    setConsultando(true);
    setBloqueio(null);
    setSelecionadas(new Set());
    try {
      const resposta = await consultar(pergunta.trim(), casoIdNumero, canceladas);
      setResultado(resposta);
      setPagina(0);
    } catch (excecao) {
      if (excecao instanceof ErroApi && excecao.status === 422) {
        setResultado(null);
        setBloqueio(excecao.message);
      } else {
        notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
      }
    } finally {
      setConsultando(false);
    }
  }

  const colunasNumericas = resultado
    ? resultado.colunas.map((_, indice) => colunaENumerica(resultado.linhas, indice))
    : [];

  // O id da nota só existe no resultado se a IA incluiu a coluna nota_id
  // (regra no prompt de app/ai/consulta_nl_sql.py); sem ela, não há download.
  const indiceNotaId = resultado ? resultado.colunas.findIndex((coluna) => coluna.toLowerCase() === "nota_id") : -1;
  const idsDoResultado =
    resultado && indiceNotaId >= 0
      ? [...new Set(resultado.linhas.map((linha) => Number(linha[indiceNotaId])).filter((id) => Number.isInteger(id)))]
      : [];

  // item_id (itens_nota.id) é a coluna que a IA inclui nas "fontes" (regra no
  // prompt de app/ai/consulta_nl_sql.py). Junta os distintos de todas as
  // consultas do plano, não só da tabela exibida.
  const idsItens = new Set<number>();
  if (resultado) {
    for (const consulta of resultado.consultas) {
      const indiceItemId = consulta.colunas.findIndex((coluna) => coluna.toLowerCase() === "item_id");
      if (indiceItemId < 0) continue;
      for (const linha of consulta.linhas) {
        const id = Number(linha[indiceItemId]);
        if (linha[indiceItemId] !== null && Number.isInteger(id)) idsItens.add(id);
      }
    }
  }

  async function handleExportarItens(formato: FormatoExportacao) {
    const ids = [...idsItens];
    if (ids.length > LIMITE_IDS_EXPORTACAO) {
      notificar(
        `O resultado tem ${ids.length} itens. Foram exportados os primeiros ${LIMITE_IDS_EXPORTACAO} (limite por exportação).`,
        "erro"
      );
    }
    if (resultado?.consultas.some((consulta) => consulta.truncado)) {
      notificar(
        "A exportação contém só as linhas exibidas (limite de 200 por consulta). O resultado completo pode ter mais itens.",
        "erro"
      );
    }
    setExportandoItens(formato);
    try {
      await exportarItensPorIds(ids.slice(0, LIMITE_IDS_EXPORTACAO), formato);
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setExportandoItens(null);
    }
  }

  const totalPaginas = resultado ? Math.max(1, Math.ceil(resultado.linhas.length / ITENS_POR_PAGINA)) : 1;
  const linhasDaPagina = resultado
    ? resultado.linhas.slice(pagina * ITENS_POR_PAGINA, (pagina + 1) * ITENS_POR_PAGINA)
    : [];

  const textoContagem = resultado ? (
    <>
      <strong>{resultado.total_linhas}</strong> {resultado.total_linhas === 1 ? "resultado encontrado" : "resultados encontrados"}
    </>
  ) : null;

  function alternarSelecao(id: number) {
    setSelecionadas((atual) => {
      const proximo = new Set(atual);
      if (proximo.has(id)) proximo.delete(id);
      else proximo.add(id);
      return proximo;
    });
  }

  function handleSelecionarTodas() {
    setSelecionadas(new Set(idsDoResultado.slice(0, LIMITE_DOWNLOAD_NOTAS)));
    if (idsDoResultado.length > LIMITE_DOWNLOAD_NOTAS) {
      notificar(
        `O resultado tem ${idsDoResultado.length} notas. Foram selecionadas as primeiras ${LIMITE_DOWNLOAD_NOTAS} (limite por download).`,
        "erro"
      );
    }
  }

  async function handleBaixar(formato: FormatoDownload) {
    setBaixando(formato);
    try {
      const ids = [...selecionadas];
      const ausentes = await (formato === "xml" ? baixarNotas(ids) : baixarDanfes(ids));
      if (ausentes > 0) notificar(mensagemAusentes(formato, ausentes), "erro");
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setBaixando(null);
    }
  }

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Consulta</h1>
        <p className={estilos.subtitulo}>Pergunte em linguagem natural sobre as notas fiscais do caso selecionado.</p>
      </div>

      <div className={estilos.blocoPergunta}>
        <label className={estilos.rotuloPergunta} htmlFor="pergunta">
          Pergunta
        </label>
        <textarea
          id="pergunta"
          className={estilos.campoPergunta}
          placeholder="Ex.: quais produtos têm maior quantidade e valor total recebido nas notas de entrada do caso selecionado?"
          value={pergunta}
          onChange={(evento) => setPergunta(evento.target.value)}
          rows={3}
          maxLength={TAMANHO_MAXIMO_PERGUNTA}
        />
        <span className={estilos.rotuloPergunta}>Notas canceladas</span>
        <div className={estilos.grupoCanceladas} role="radiogroup" aria-label="Notas canceladas">
          {(["excluir", "incluir", "somente"] as const).map((opcao) => (
            <label key={opcao} className={estilos.opcaoCanceladas}>
              <input
                type="radio"
                name="canceladas"
                value={opcao}
                checked={canceladas === opcao}
                onChange={() => setCanceladas(opcao)}
                disabled={consultando}
              />
              {ROTULO_CANCELADAS[opcao]}
            </label>
          ))}
        </div>
        <p className={estilos.ajudaCanceladas}>
          Com "Sem canceladas", os totais em quilos vêm da contagem de itens, que tira a nota cancelada dos totais no recálculo seguinte ao cancelamento. Com "Incluir canceladas" ou "Só canceladas", a consulta calcula pelas notas e pelos itens das notas, e os totais podem vir na unidade de cada item, sem a conversão para quilos e sem o desconto de devoluções que a contagem faz.
        </p>
        <div className={estilos.acaoConsultar}>
          <span className={estilos.contadorPergunta}>
            {pergunta.length}/{TAMANHO_MAXIMO_PERGUNTA}
          </span>
          <Botao onClick={handleConsultar} disabled={!pergunta.trim() || consultando}>
            {consultando ? "Consultando..." : "Consultar"}
          </Botao>
        </div>
      </div>

      {bloqueio && (
        <div className={estilos.blocoBloqueado}>
          <p className={estilos.rotuloStatus}>STATUS DA CONSULTA</p>
          <Badge status="erro" rotulo="Bloqueada" />
          <div className={estilos.caixaBloqueio}>
            <p className={estilos.bloqueioTitulo}>Consulta recusada: {bloqueio}</p>
          </div>
        </div>
      )}

      {resultado && resultado.aviso_contagem && (
        <div className={estilos.avisoContagem} role="alert">
          {resultado.aviso_contagem}
        </div>
      )}

      {resultado && resultado.aviso_canceladas && (
        <div className={estilos.avisoContagem} role="alert">
          {resultado.aviso_canceladas}
        </div>
      )}

      {resultado && resultado.aviso_catalogo && (
        <div className={estilos.avisoContagem} role="alert">
          {resultado.aviso_catalogo}
        </div>
      )}

      {resultado && resultado.aviso_quantidade && (
        <div className={estilos.avisoContagem} role="alert">
          {resultado.aviso_quantidade.texto}{" "}
          <Link
            to={`/casos/${casoId}/auditoria-contagem/quantidade${
              resultado.aviso_quantidade.produto_canonico_ids.length === 1
                ? `?produto_canonico_id=${resultado.aviso_quantidade.produto_canonico_ids[0]}`
                : ""
            }`}
            className={estilos.linkAviso}
          >
            Abrir a fila de normalização
          </Link>
        </div>
      )}

      {resultado?.canceladas && (
        <p className={estilos.escolhaUsada}>
          Opção marcada: {ROTULO_CANCELADAS[resultado.canceladas]}
          {resultado.canceladas_conferida === true ? ", aplicada nesta consulta." : "."}
        </p>
      )}

      {resultado && resultado.resposta && (
        <div className={estilos.blocoResposta}>
          <p className={estilos.rotuloPergunta}>Resposta</p>
          <p className={estilos.caixaResposta}>{resultado.resposta}</p>
        </div>
      )}

      {resultado && resultado.resposta_pretendida && !resultado.resposta && (
        <div className={estilos.blocoResposta}>
          <p className={estilos.rotuloPergunta}>Resposta</p>
          <p className={estilos.avisoRespostaIndisponivel}>
            Não foi possível montar uma resposta objetiva com segurança para essa pergunta. Confira os resultados abaixo.
          </p>
        </div>
      )}

      {resultado && resultado.linhas.length === 0 && (
        <div className={estilos.estadoVazio}>
          <p className={estilos.estadoVazioTitulo}>Nenhum resultado para essa pergunta</p>
          <p className={estilos.estadoVazioTexto}>
            Tente reformular a pergunta ou verifique se o produto aparece nas notas do caso selecionado.
          </p>
        </div>
      )}

      {resultado && resultado.linhas.length > 0 && (
        <Card>
          {resultado.resposta && <p className={estilos.tituloFontes}>Fontes da resposta</p>}
          {resultado.fontes_truncadas && (
            <p className={estilos.avisoTruncado}>
              Mostrando as primeiras {resultado.total_linhas} linhas -- o resultado completo pode ter mais.
            </p>
          )}
          {idsItens.size > 0 && (
            <div className={estilos.exportarItens}>
              <Botao
                variante="secundario"
                onClick={() => handleExportarItens("csv")}
                disabled={exportandoItens !== null}
              >
                {exportandoItens === "csv" ? "Exportando..." : "Exportar itens (CSV)"}
              </Botao>
              <Botao
                variante="secundario"
                onClick={() => handleExportarItens("xlsx")}
                disabled={exportandoItens !== null}
              >
                {exportandoItens === "xlsx" ? "Exportando..." : "Exportar itens (XLSX)"}
              </Botao>
              <span className={estilos.contagem}>{idsItens.size} itens distintos nas fontes</span>
            </div>
          )}
          {indiceNotaId >= 0 ? (
            <BarraSelecaoNotas
              selecionadas={selecionadas.size}
              baixando={baixando}
              onSelecionarTodas={handleSelecionarTodas}
              onLimpar={() => setSelecionadas(new Set())}
              onBaixar={handleBaixar}
              resumo={textoContagem}
            />
          ) : (
            <p className={estilos.contagem}>{textoContagem}</p>
          )}
          <div className={estilos.tabelaWrapper}>
            <table className={estilos.tabela}>
              <thead>
                <tr>
                  {indiceNotaId >= 0 && <th aria-label="Seleção" />}
                  {resultado.colunas.map((coluna, indice) => (
                    <th key={coluna} className={colunasNumericas[indice] ? estilos.celulaNumerica : undefined}>
                      {coluna}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {linhasDaPagina.map((linha, indiceLinha) => (
                  // eslint-disable-next-line react/no-array-index-key -- a API não devolve um id de linha
                  <tr key={indiceLinha}>
                    {indiceNotaId >= 0 && (
                      <td>
                        <input
                          type="checkbox"
                          checked={selecionadas.has(Number(linha[indiceNotaId]))}
                          onChange={() => alternarSelecao(Number(linha[indiceNotaId]))}
                          aria-label={`Selecionar nota ${formatarCelula(linha[indiceNotaId])}`}
                        />
                      </td>
                    )}
                    {linha.map((valor, indiceColuna) => (
                      <td
                        key={indiceColuna}
                        className={colunasNumericas[indiceColuna] ? estilos.celulaNumerica : undefined}
                      >
                        {formatarCelula(valor)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {resultado && totalPaginas > 1 && (
        <div className={estilos.paginacao}>
          <Botao variante="secundario" onClick={() => setPagina((atual) => atual - 1)} disabled={pagina === 0}>
            Página anterior
          </Botao>
          <span>
            Página {pagina + 1} de {totalPaginas}
          </span>
          <Botao
            variante="secundario"
            onClick={() => setPagina((atual) => atual + 1)}
            disabled={pagina >= totalPaginas - 1}
          >
            Próxima página
          </Botao>
        </div>
      )}

      {resultado && (
        <details className={estilos.blocoSql}>
          <summary>SQL executado ({resultado.consultas.length} consulta{resultado.consultas.length === 1 ? "" : "s"})</summary>
          <pre className={estilos.codigoSql}>{resultado.sql_gerado}</pre>
        </details>
      )}

      {consultando && (
        <div className={estilos.avisoConsultando} role="status">
          <span className={estilos.spinner} />
          <span>Consultando, isso pode demorar um pouco...</span>
        </div>
      )}
    </div>
  );
}
