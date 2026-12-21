import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ativarRegra,
  criarRegraVocabulario,
  desativarRegra,
  gerarPreviaRegra,
  listarVocabulario,
  previaDoConflito,
  rejeitarRegra,
} from "../../api/agente";
import { ErroApi } from "../../api/cliente";
import type { PreviaRegraVocabulario, RegraVocabulario, StatusRegraVocabulario } from "../../api/tipos";
import { useAuth } from "../../auth/ContextoAuth";
import { ehAdministrador } from "../../auth/papeis";
import { Badge, type StatusBadge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { CampoTexto } from "../../componentes/CampoTexto";
import { Card } from "../../componentes/Card";
import { Modal } from "../../componentes/Modal";
import { Paginacao } from "../../componentes/Paginacao";
import { Tabela, type ColunaTabela } from "../../componentes/Tabela";
import { useToast } from "../../componentes/Toast";
import estilos from "./Produtos.module.css";
import estilosVocabulario from "./AbaVocabulario.module.css";

const LIMITE_REGRAS = 20;
const LIMITE_MOTIVO = 500;
// Quantos ids de itens em conflito a tela lista (a API devolve no máximo 200).
const IDS_EM_CONFLITO_VISIVEIS = 20;

const FILTROS_STATUS: { valor: StatusRegraVocabulario | "todas"; rotulo: string }[] = [
  { valor: "todas", rotulo: "Todas" },
  { valor: "proposta", rotulo: "Propostas" },
  { valor: "ativa", rotulo: "Ativas" },
  { valor: "rejeitada", rotulo: "Rejeitadas" },
  { valor: "desativada", rotulo: "Desativadas" },
];

const STATUS_PARA_BADGE: Record<StatusRegraVocabulario, StatusBadge> = {
  proposta: "pendente",
  ativa: "sucesso",
  rejeitada: "erro",
  desativada: "neutro",
};

const STATUS_PARA_ROTULO: Record<StatusRegraVocabulario, string> = {
  proposta: "Proposta",
  ativa: "Ativa",
  rejeitada: "Rejeitada",
  desativada: "Desativada",
};

function mensagemDoErro(erro: unknown, padrao: string): string {
  return erro instanceof ErroApi ? erro.message : padrao;
}

/** Resumo da prévia: o que a regra toca, o que conflita e o que resolveria. */
function ResumoPrevia({ previa }: { previa: PreviaRegraVocabulario }) {
  return (
    <div className={estilosVocabulario.previa}>
      <span>
        <strong>{previa.itens_tocados}</strong> {previa.itens_tocados === 1 ? "item tocado" : "itens tocados"}
      </span>
      <span className={previa.conflitos > 0 ? estilosVocabulario.conflito : undefined}>
        <strong>{previa.conflitos}</strong> {previa.conflitos === 1 ? "conflito" : "conflitos"}
      </span>
      <span>
        <strong>{previa.pendentes_resolvidos}</strong>{" "}
        {previa.pendentes_resolvidos === 1 ? "pendente resolvido" : "pendentes resolvidos"}
      </span>
    </div>
  );
}

function ListaItensEmConflito({ ids, total }: { ids: number[]; total: number }) {
  if (total === 0) return null;
  const visiveis = ids.slice(0, IDS_EM_CONFLITO_VISIVEIS);
  return (
    <p className={estilos.avisoModal}>
      Itens já vinculados que passariam a outro produto (ids): {visiveis.join(", ")}
      {total > visiveis.length ? ` e mais ${total - visiveis.length}` : ""}.
    </p>
  );
}

type Acao =
  | { tipo: "rejeitar"; regra: RegraVocabulario }
  | { tipo: "desativar"; regra: RegraVocabulario }
  | { tipo: "substituir"; regra: RegraVocabulario }
  | { tipo: "criar" }
  | { tipo: "conflito"; regra: RegraVocabulario; mensagem: string; previa: PreviaRegraVocabulario };

export function AbaVocabulario() {
  const { casoId } = useParams<{ casoId: string }>();
  const casoIdNumero = Number(casoId);
  const queryClient = useQueryClient();
  const { notificar } = useToast();
  const { usuario } = useAuth();
  const ehAdmin = ehAdministrador(usuario?.role);

  const [statusFiltro, setStatusFiltro] = useState<StatusRegraVocabulario | "todas">("proposta");
  const [offset, setOffset] = useState(0);
  const [acao, setAcao] = useState<Acao | null>(null);

  const regras = useQuery({
    queryKey: ["vocabulario", casoIdNumero, statusFiltro, offset],
    queryFn: () =>
      listarVocabulario({
        clienteCasoId: casoIdNumero,
        status: statusFiltro === "todas" ? undefined : statusFiltro,
        limit: LIMITE_REGRAS,
        offset,
      }),
  });

  async function atualizar() {
    // Ativar uma regra muda o que a triagem resolve, mas não as sugestões já gravadas: só a lista de regras e o card.
    await queryClient.invalidateQueries({ queryKey: ["vocabulario", casoIdNumero] });
    await queryClient.invalidateQueries({ queryKey: ["agente-metricas", casoIdNumero] });
  }

  const previa = useMutation({
    mutationFn: (regra: RegraVocabulario) => gerarPreviaRegra(regra.id),
    onSuccess: async (resultado) => {
      notificar(
        resultado.conflitos > 0
          ? `Prévia pronta: ${resultado.conflitos} conflito(s) com itens já vinculados. A regra não poderá ser ativada.`
          : "Prévia pronta.",
        resultado.conflitos > 0 ? "erro" : "sucesso"
      );
      await atualizar();
    },
    onError: (erro) => notificar(mensagemDoErro(erro, "Erro ao gerar a prévia."), "erro"),
  });

  const ativar = useMutation({
    mutationFn: (regra: RegraVocabulario) => ativarRegra(regra.id),
    onSuccess: async () => {
      notificar("Regra ativada. Vale a partir da próxima normalização.", "sucesso");
      await atualizar();
    },
    onError: async (erro, regra) => {
      const previaConflito = previaDoConflito(erro);
      if (previaConflito) {
        setAcao({ tipo: "conflito", regra, mensagem: (erro as ErroApi).message, previa: previaConflito });
      } else {
        notificar(mensagemDoErro(erro, "Erro ao ativar a regra."), "erro");
      }
      await atualizar();
    },
  });

  function fecharEAtualizar() {
    setAcao(null);
    void atualizar();
  }

  const colunas: ColunaTabela<RegraVocabulario>[] = [
    {
      chave: "regra",
      titulo: "Regra",
      renderizar: (regra) => (
        <>
          <span className={estilos.pilula}>
            {regra.termo_origem} <span className={estilosVocabulario.seta}>→</span> {regra.termo_destino}
          </span>
          {regra.substitui_regra_id !== null && (
            <div className={estilos.textoVinculado}>Substitui a regra #{regra.substitui_regra_id}</div>
          )}
        </>
      ),
    },
    {
      chave: "status",
      titulo: "Status",
      renderizar: (regra) => (
        <>
          <Badge status={STATUS_PARA_BADGE[regra.status]} rotulo={STATUS_PARA_ROTULO[regra.status]} />
          {regra.status === "rejeitada" && regra.motivo_rejeicao && (
            <div className={estilos.textoVinculado}>Motivo: {regra.motivo_rejeicao}</div>
          )}
        </>
      ),
    },
    {
      chave: "origem",
      titulo: "Aprendida de",
      renderizar: (regra) =>
        regra.descricao_origem ? (
          <>
            <div>{regra.descricao_origem}</div>
            {regra.nome_canonico_origem && (
              <div className={estilos.textoVinculado}>Canônico: {regra.nome_canonico_origem}</div>
            )}
          </>
        ) : (
          <span className={estilos.textoVinculado}>Criada à mão</span>
        ),
    },
    {
      chave: "previa",
      titulo: "Prévia",
      renderizar: (regra) =>
        regra.previa ? (
          <>
            <ResumoPrevia previa={regra.previa} />
            {regra.previa.conflitos > 0 && (
              <ListaItensEmConflito ids={regra.previa.itens_em_conflito} total={regra.previa.conflitos} />
            )}
          </>
        ) : regra.status === "proposta" ? (
          <span className={estilos.textoVinculado}>Ainda sem prévia</span>
        ) : (
          "-"
        ),
    },
    { chave: "usos", titulo: "Usos", largura: "60px", renderizar: (regra) => regra.vezes_usada },
    {
      chave: "acoes",
      titulo: "Ações",
      renderizar: (regra) => {
        if (!ehAdmin) return <span className={estilos.textoVinculado}>Somente leitura</span>;
        if (regra.status === "proposta") {
          const ocupado = previa.isPending || ativar.isPending;
          return (
            <div className={estilosVocabulario.acoes}>
              <Botao variante="secundario" disabled={ocupado} onClick={() => previa.mutate(regra)}>
                {regra.previa ? "Refazer prévia" : "Gerar prévia"}
              </Botao>
              <Botao
                disabled={ocupado || regra.previa === null}
                title={regra.previa === null ? "Gere a prévia antes de ativar." : "Ativar a regra"}
                onClick={() => ativar.mutate(regra)}
              >
                Ativar
              </Botao>
              <Botao variante="secundario" disabled={ocupado} onClick={() => setAcao({ tipo: "rejeitar", regra })}>
                Rejeitar
              </Botao>
            </div>
          );
        }
        if (regra.status === "ativa") {
          return (
            <div className={estilosVocabulario.acoes}>
              <Botao variante="secundario" onClick={() => setAcao({ tipo: "substituir", regra })}>
                Substituir
              </Botao>
              <Botao variante="secundario" onClick={() => setAcao({ tipo: "desativar", regra })}>
                Desativar
              </Botao>
            </div>
          );
        }
        return "-";
      },
    },
  ];

  return (
    <>
      <div className={estilos.barraFiltros}>
        {FILTROS_STATUS.map((item) => (
          <button
            key={item.valor}
            type="button"
            className={`${estilos.filtroStatus} ${statusFiltro === item.valor ? estilos.filtroStatusAtivo : ""}`}
            onClick={() => {
              setStatusFiltro(item.valor);
              setOffset(0);
            }}
          >
            {item.rotulo}
          </button>
        ))}
        <span className={estilosVocabulario.quantidadeRegras} role="status">
          {regras.data ? `${regras.data.total} ${regras.data.total === 1 ? "regra" : "regras"}` : "-"}
        </span>
        {ehAdmin && <Botao onClick={() => setAcao({ tipo: "criar" })}>Nova regra</Botao>}
      </div>

      {!ehAdmin && (
        <p className={estilos.avisoModal}>
          Só administradores criam, ativam, rejeitam ou desativam regras. Você pode consultar o vocabulário do caso.
        </p>
      )}

      <Card>
        {regras.isError ? (
          <p role="alert">{mensagemDoErro(regras.error, "Erro ao buscar as regras de vocabulário.")}</p>
        ) : (
          <Tabela
            colunas={colunas}
            linhas={regras.data?.itens ?? []}
            chaveLinha={(linha) => linha.id}
            vazio={
              statusFiltro === "proposta"
                ? "Nenhuma regra proposta. As regras surgem quando uma sugestão da IA é aprovada."
                : "Nenhuma regra encontrada com esse status."
            }
          />
        )}
        {regras.data && (
          <Paginacao offset={offset} limite={LIMITE_REGRAS} total={regras.data.total} onMudar={setOffset} />
        )}
      </Card>

      {acao?.tipo === "rejeitar" && (
        <ModalRejeitar regra={acao.regra} onFechar={() => setAcao(null)} onConcluido={fecharEAtualizar} />
      )}
      {acao?.tipo === "desativar" && (
        <ModalDesativar regra={acao.regra} onFechar={() => setAcao(null)} onConcluido={fecharEAtualizar} />
      )}
      {acao?.tipo === "substituir" && (
        <ModalNovaRegra
          casoId={casoIdNumero}
          substitui={acao.regra}
          onFechar={() => setAcao(null)}
          onConcluido={() => {
            setStatusFiltro("proposta");
            setOffset(0);
            fecharEAtualizar();
          }}
        />
      )}
      {acao?.tipo === "criar" && (
        <ModalNovaRegra
          casoId={casoIdNumero}
          onFechar={() => setAcao(null)}
          onConcluido={() => {
            setStatusFiltro("proposta");
            setOffset(0);
            fecharEAtualizar();
          }}
        />
      )}
      {acao?.tipo === "conflito" && (
        <Modal
          aberto
          onFechar={() => setAcao(null)}
          titulo="Ativação recusada"
          descricao={`Regra ${acao.regra.termo_origem} → ${acao.regra.termo_destino}`}
        >
          <div className={estilos.formModal}>
            <p role="alert" className={estilosVocabulario.mensagemConflito}>
              {acao.mensagem}
            </p>
            <ResumoPrevia previa={acao.previa} />
            <ListaItensEmConflito ids={acao.previa.itens_em_conflito} total={acao.previa.conflitos} />
            <p className={estilos.avisoModal}>
              Corrija o vínculo desses itens na aba Produtos Canônicos ou rejeite a regra. Depois, refaça a prévia.
            </p>
            <div className={estilos.acoesModal}>
              <Botao onClick={() => setAcao(null)}>Entendi</Botao>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}

interface ModalRegraProps {
  regra: RegraVocabulario;
  onFechar: () => void;
  onConcluido: () => void;
}

function ModalRejeitar({ regra, onFechar, onConcluido }: ModalRegraProps) {
  const { notificar } = useToast();
  const [motivo, setMotivo] = useState("");
  const [enviando, setEnviando] = useState(false);
  const motivoLimpo = motivo.trim();
  const valido = motivoLimpo.length >= 1 && motivoLimpo.length <= LIMITE_MOTIVO;

  async function handleSubmit(evento: FormEvent) {
    evento.preventDefault();
    if (!valido) return;
    setEnviando(true);
    try {
      await rejeitarRegra(regra.id, motivoLimpo);
      notificar("Regra rejeitada. Ela não será proposta de novo pelo agente.", "sucesso");
      onConcluido();
    } catch (erro) {
      notificar(mensagemDoErro(erro, "Erro ao rejeitar a regra."), "erro");
      setEnviando(false);
    }
  }

  return (
    <Modal aberto onFechar={onFechar} titulo="Rejeitar regra" descricao={`${regra.termo_origem} → ${regra.termo_destino}`}>
      <form onSubmit={handleSubmit} className={estilos.formModal}>
        <div className={estilos.grupoCampo}>
          <label htmlFor="motivo-rejeicao">Motivo (obrigatório)</label>
          <textarea
            id="motivo-rejeicao"
            className={estilosVocabulario.areaMotivo}
            value={motivo}
            maxLength={LIMITE_MOTIVO}
            rows={4}
            onChange={(evento) => setMotivo(evento.target.value)}
            required
          />
          <span className={estilos.textoVinculado}>
            {motivoLimpo.length} de {LIMITE_MOTIVO} caracteres
          </span>
        </div>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao type="submit" disabled={!valido || enviando}>
            {enviando ? "Rejeitando..." : "Rejeitar regra"}
          </Botao>
        </div>
      </form>
    </Modal>
  );
}

function ModalDesativar({ regra, onFechar, onConcluido }: ModalRegraProps) {
  const { notificar } = useToast();
  const [enviando, setEnviando] = useState(false);

  async function confirmar() {
    setEnviando(true);
    try {
      await desativarRegra(regra.id);
      notificar("Regra desativada.", "sucesso");
      onConcluido();
    } catch (erro) {
      notificar(mensagemDoErro(erro, "Erro ao desativar a regra."), "erro");
      setEnviando(false);
    }
  }

  return (
    <Modal aberto onFechar={onFechar} titulo="Desativar regra" descricao={`${regra.termo_origem} → ${regra.termo_destino}`}>
      <div className={estilos.formModal}>
        <p className={estilos.avisoModal}>
          A regra deixa de valer na próxima normalização. Ela não é apagada nem reativada: para voltar a usar o par, crie
          uma regra nova. As sugestões pendentes que ela gerou continuam na lista.
        </p>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao onClick={confirmar} disabled={enviando}>
            {enviando ? "Desativando..." : "Desativar regra"}
          </Botao>
        </div>
      </div>
    </Modal>
  );
}

interface ModalNovaRegraProps {
  casoId: number;
  /** Regra ativa a trocar: o termo de origem fica fixo e a nova regra a substitui ao ser ativada. */
  substitui?: RegraVocabulario;
  onFechar: () => void;
  onConcluido: () => void;
}

function ModalNovaRegra({ casoId, substitui, onFechar, onConcluido }: ModalNovaRegraProps) {
  const { notificar } = useToast();
  const [origem, setOrigem] = useState(substitui?.termo_origem ?? "");
  const [destino, setDestino] = useState("");
  const [enviando, setEnviando] = useState(false);
  const valido = origem.trim().length > 0 && destino.trim().length > 0;

  async function handleSubmit(evento: FormEvent) {
    evento.preventDefault();
    if (!valido) return;
    setEnviando(true);
    try {
      await criarRegraVocabulario(casoId, origem.trim(), destino.trim(), substitui?.id);
      notificar("Regra criada como proposta. Gere a prévia para poder ativá-la.", "sucesso");
      onConcluido();
    } catch (erro) {
      notificar(mensagemDoErro(erro, "Erro ao criar a regra."), "erro");
      setEnviando(false);
    }
  }

  return (
    <Modal
      aberto
      onFechar={onFechar}
      titulo={substitui ? "Substituir regra" : "Nova regra de vocabulário"}
      descricao={
        substitui
          ? `A nova regra troca a regra #${substitui.id} (${substitui.termo_origem} → ${substitui.termo_destino}) quando for ativada.`
          : "Troca uma sequência de palavras por outra na descrição do item, só neste caso."
      }
    >
      <form onSubmit={handleSubmit} className={estilos.formModal}>
        <CampoTexto
          rotulo="Termo de origem (como aparece na nota)"
          value={origem}
          maxLength={500}
          readOnly={substitui !== undefined}
          onChange={(evento) => setOrigem(evento.target.value)}
          required
        />
        <CampoTexto
          rotulo="Termo de destino (como o nome do produto)"
          value={destino}
          maxLength={500}
          onChange={(evento) => setDestino(evento.target.value)}
          required
        />
        <p className={estilos.avisoModal}>
          Os termos são normalizados pelo sistema. Não vale para marca, unidade nem tamanho de embalagem. A regra nasce
          como proposta e só passa a valer depois da prévia e da ativação.
        </p>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao type="submit" disabled={!valido || enviando}>
            {enviando ? "Criando..." : "Criar regra"}
          </Botao>
        </div>
      </form>
    </Modal>
  );
}
