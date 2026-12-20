import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { obterMetricasAgente } from "../../api/agente";
import type { CicloAgente, MetricasAgente, ModoAgente } from "../../api/tipos";
import { Badge, type StatusBadge } from "../../componentes/Badge";
import { Card } from "../../componentes/Card";
import estilos from "./CardAgente.module.css";

const ROTULO_MODO: Record<ModoAgente, string> = {
  desligado: "Desligado",
  sombra: "Sombra",
  ativo: "Ativo",
};

const BADGE_MODO: Record<ModoAgente, StatusBadge> = {
  desligado: "neutro",
  sombra: "info",
  ativo: "sucesso",
};

// Status que `ganchos.encerrar_ciclo` grava (o do resultado da task) e os de leitura de `critico.metricas`.
const ROTULO_STATUS_CICLO: Record<string, string> = {
  em_andamento: "em andamento",
  ok: "concluído",
  vazio: "sem itens pendentes",
  falha_lote: "interrompido por falha em um lote",
  falha_filtro: "falha no filtro por nome",
  ja_em_andamento: "recusado: já havia normalização em andamento",
  erro_inesperado: "erro inesperado",
  interrompida: "interrompido (o processamento caiu)",
};

/** Itens resolvidos por regra sobre as chaves pendentes do ciclo; zero quando não há chave. */
export function coberturaDoCiclo(ciclo: CicloAgente): number {
  if (ciclo.chaves_pendentes <= 0) return 0;
  return (ciclo.resolvidas_sim_exato + ciclo.resolvidas_vocabulario) / ciclo.chaves_pendentes;
}

function percentual(valor: number): string {
  return `${(valor * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`;
}

function dataHora(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString("pt-BR") : "-";
}

function acertoTexto(revisadas: number, acertos: number): string {
  if (revisadas === 0) return "sem revisões";
  return `${percentual(acertos / revisadas)} (${acertos} de ${revisadas})`;
}

const LARGURA = 320;
const ALTURA = 110;
const MARGEM = { topo: 10, direita: 8, base: 22, esquerda: 30 };

interface GraficoCiclosProps {
  titulo: string;
  descricao: string;
  ciclos: CicloAgente[];
  valor: (ciclo: CicloAgente) => number;
  /** Teto fixo do eixo (cobertura vai de 0 a 1); sem ele, usa o maior valor da série. */
  teto?: number;
  formatar: (valor: number) => string;
}

/** Barras por ciclo em SVG: ciclos em sombra ficam vazados (a regra só previu, a IA foi chamada igual). */
function GraficoCiclos({ titulo, descricao, ciclos, valor, teto, formatar }: GraficoCiclosProps) {
  const valores = ciclos.map(valor);
  const maximo = teto ?? Math.max(1, ...valores);
  const areaLargura = LARGURA - MARGEM.esquerda - MARGEM.direita;
  const areaAltura = ALTURA - MARGEM.topo - MARGEM.base;
  const passo = areaLargura / ciclos.length;
  const larguraBarra = Math.min(28, passo * 0.7);

  return (
    <figure className={estilos.grafico}>
      <figcaption className={estilos.tituloGrafico}>{titulo}</figcaption>
      <svg viewBox={`0 0 ${LARGURA} ${ALTURA}`} role="img" aria-label={`${titulo}. ${descricao}`}>
        <title>{titulo}</title>
        <desc>{descricao}</desc>
        <line
          x1={MARGEM.esquerda}
          x2={LARGURA - MARGEM.direita}
          y1={MARGEM.topo + areaAltura}
          y2={MARGEM.topo + areaAltura}
          className={estilos.eixo}
        />
        <text x={MARGEM.esquerda - 4} y={MARGEM.topo + 4} className={estilos.textoEixo} textAnchor="end">
          {formatar(maximo)}
        </text>
        <text x={MARGEM.esquerda - 4} y={MARGEM.topo + areaAltura} className={estilos.textoEixo} textAnchor="end">
          {formatar(0)}
        </text>
        {ciclos.map((ciclo, indice) => {
          const altura = maximo > 0 ? (valores[indice] / maximo) * areaAltura : 0;
          const x = MARGEM.esquerda + passo * indice + (passo - larguraBarra) / 2;
          const y = MARGEM.topo + areaAltura - altura;
          return (
            <g key={ciclo.id}>
              <rect
                x={x}
                y={y}
                width={larguraBarra}
                height={Math.max(altura, valores[indice] > 0 ? 1 : 0)}
                className={ciclo.modo === "sombra" ? estilos.barraSombra : estilos.barra}
              >
                <title>{`Ciclo ${indice + 1} (${ciclo.modo}): ${formatar(valores[indice])}`}</title>
              </rect>
              <text x={x + larguraBarra / 2} y={ALTURA - 8} className={estilos.textoEixo} textAnchor="middle">
                {indice + 1}
              </text>
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

function Conteudo({ metricas }: { metricas: MetricasAgente }) {
  const { ciclos, acerto, regras } = metricas;
  const ultimo = ciclos.length > 0 ? ciclos[ciclos.length - 1] : null;
  const emSombra = ultimo?.modo === "sombra";
  const algumaSombra = ciclos.some((ciclo) => ciclo.modo === "sombra");

  return (
    <>
      <div className={estilos.metricas}>
        <div className={estilos.metrica}>
          <span className={estilos.rotulo}>Último ciclo</span>
          {ultimo ? (
            <>
              <strong className={estilos.valorMedio}>{dataHora(ultimo.iniciado_em)}</strong>
              <span className={estilos.detalhe}>
                {ROTULO_STATUS_CICLO[ultimo.status] ?? ultimo.status} · {ultimo.chaves_pendentes} chave(s) pendente(s) ·{" "}
                {ultimo.chamadas_ia} chamada(s) à IA
              </span>
            </>
          ) : (
            <span className={estilos.detalhe}>Nenhum ciclo ainda. O primeiro nasce na próxima normalização.</span>
          )}
        </div>

        <div className={estilos.metrica}>
          <span className={estilos.rotulo}>{emSombra ? "Cobertura prevista por regra" : "Cobertura por regra"}</span>
          {ultimo ? (
            <>
              <strong className={estilos.valor}>{percentual(coberturaDoCiclo(ultimo))}</strong>
              <span className={estilos.detalhe}>
                {ultimo.resolvidas_sim_exato + ultimo.resolvidas_vocabulario} de {ultimo.chaves_pendentes} chave(s):{" "}
                {ultimo.resolvidas_sim_exato} por histórico, {ultimo.resolvidas_vocabulario} por vocabulário
              </span>
            </>
          ) : (
            <strong className={estilos.valor}>-</strong>
          )}
        </div>

        <div className={estilos.metrica}>
          <span className={estilos.rotulo}>Acerto na primeira revisão</span>
          <span className={estilos.linhaAcerto}>
            <Badge status="sucesso" rotulo="Regra" /> {acertoTexto(acerto.regra.revisadas, acerto.regra.acertos)}
          </span>
          <span className={estilos.linhaAcerto}>
            <Badge status="neutro" rotulo="IA" /> {acertoTexto(acerto.ia.revisadas, acerto.ia.acertos)}
          </span>
        </div>

        <div className={estilos.metrica}>
          <span className={estilos.rotulo}>Vocabulário</span>
          <strong className={estilos.valor}>{regras.ativa}</strong>
          <span className={estilos.detalhe}>
            ativa(s) · {regras.proposta} proposta(s) · {regras.rejeitada} rejeitada(s) · {regras.desativada} desativada(s)
          </span>
        </div>
      </div>

      {emSombra && (
        <p className={estilos.aviso} role="note">
          Modo sombra: o agente calcula o que a regra resolveria e registra, mas todos os itens ainda vão à IA. A
          cobertura acima é uma previsão, e as chamadas à IA não caem por causa dela.
        </p>
      )}

      {ciclos.length > 0 && (
        <div className={estilos.graficos}>
          <GraficoCiclos
            titulo="Chamadas à IA por ciclo"
            descricao={`${ciclos.length} ciclo(s), do mais antigo ao mais recente.`}
            ciclos={ciclos}
            valor={(ciclo) => ciclo.chamadas_ia}
            formatar={(valor) => String(Math.round(valor))}
          />
          <GraficoCiclos
            titulo={algumaSombra ? "Cobertura por regra por ciclo (prevista em sombra)" : "Cobertura por regra por ciclo"}
            descricao={`${ciclos.length} ciclo(s), do mais antigo ao mais recente.`}
            ciclos={ciclos}
            valor={coberturaDoCiclo}
            teto={1}
            formatar={(valor) => `${Math.round(valor * 100)}%`}
          />
        </div>
      )}
      {ciclos.length > 0 && algumaSombra && (
        <p className={estilos.legenda}>Barras vazadas: ciclos em modo sombra. Barras cheias: ciclos em modo ativo.</p>
      )}
    </>
  );
}

export function CardAgente() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);

  const metricas = useQuery({
    queryKey: ["agente-metricas", casoIdNumero],
    queryFn: () => obterMetricasAgente(casoIdNumero),
  });

  const dados = metricas.data;

  return (
    <Card className={estilos.card}>
      <div className={estilos.cabecalho}>
        <h2 className={estilos.titulo}>Agente de normalização</h2>
        {dados && (
          <div className={estilos.selos}>
            <Badge status={BADGE_MODO[dados.modo]} rotulo={`Modo ${ROTULO_MODO[dados.modo].toLowerCase()}`} />
            <Badge status="neutro" rotulo={dados.disparo === "automatico" ? "Disparo automático" : "Disparo manual"} />
          </div>
        )}
      </div>

      {metricas.isLoading && <p className={estilos.detalhe}>Carregando métricas do agente...</p>}
      {metricas.isError && (
        <p className={estilos.detalhe} role="alert">
          Não foi possível carregar as métricas do agente.
        </p>
      )}
      {dados && dados.modo === "desligado" && dados.ciclos.length === 0 ? (
        <p className={estilos.detalhe}>
          O agente está desligado neste ambiente (<code>AGENTE_MODO=desligado</code>). A normalização funciona como antes:
          tudo vai para a IA.
        </p>
      ) : (
        dados && <Conteudo metricas={dados} />
      )}
    </Card>
  );
}
