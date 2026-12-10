import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { atualizarPerfil, alterarSenha } from "../../api/auth";
import {
  bloquearUsuario,
  desbloquearUsuario,
  editarPapelUsuario,
  listarUsuarios,
  redefinirSenhaUsuario,
} from "../../api/usuarios";
import { ErroApi } from "../../api/cliente";
import type { RoleUsuario, StatusCadastro, UsuarioAdmin } from "../../api/tipos";
import { useAuth } from "../../auth/ContextoAuth";
import {
  BADGE_PAPEL,
  ROTULO_PAPEL,
  ehAdministrador,
  ehSuperadministrador,
  podeBloquear,
} from "../../auth/papeis";
import { Badge, type StatusBadge } from "../../componentes/Badge";
import { Botao } from "../../componentes/Botao";
import { CampoTexto } from "../../componentes/CampoTexto";
import { Card } from "../../componentes/Card";
import { Modal } from "../../componentes/Modal";
import { Paginacao } from "../../componentes/Paginacao";
import { Select } from "../../componentes/Select";
import { Tabela, type ColunaTabela } from "../../componentes/Tabela";
import { useToast } from "../../componentes/Toast";
import estilos from "./Configuracoes.module.css";

type Aba = "perfil" | "usuarios";

const STATUS_PARA_BADGE: Record<StatusCadastro, StatusBadge> = {
  pendente: "pendente",
  aprovado: "sucesso",
  reprovado: "erro",
};

const STATUS_PARA_ROTULO: Record<StatusCadastro, string> = {
  pendente: "Pendente",
  aprovado: "Aprovado",
  reprovado: "Reprovado",
};

const OPCOES_ROLE: { valor: RoleUsuario | ""; rotulo: string }[] = [
  { valor: "", rotulo: "Todos os papéis" },
  { valor: "superadministrador", rotulo: "Superadministrador" },
  { valor: "administrador", rotulo: "Administrador" },
  { valor: "comum", rotulo: "Comum" },
];

const OPCOES_STATUS: { valor: StatusCadastro | ""; rotulo: string }[] = [
  { valor: "", rotulo: "Todos os status" },
  { valor: "pendente", rotulo: "Pendente" },
  { valor: "aprovado", rotulo: "Aprovado" },
  { valor: "reprovado", rotulo: "Reprovado" },
];

const LIMITE_USUARIOS = 20;

export function Configuracoes() {
  const { usuario } = useAuth();
  const ehAdmin = ehAdministrador(usuario?.role);
  const [aba, setAba] = useState<Aba>("perfil");

  return (
    <div className={estilos.pagina}>
      <div className={estilos.cabecalho}>
        <h1 className={estilos.titulo}>Configurações</h1>
        <p className={estilos.subtitulo}>Gerencie sua conta e os usuários do escritório</p>
      </div>

      <div className={estilos.tabs}>
        <button
          type="button"
          className={`${estilos.tab} ${aba === "perfil" ? estilos.tabAtiva : ""}`}
          onClick={() => setAba("perfil")}
        >
          Perfil
        </button>
        {ehAdmin && (
          <button
            type="button"
            className={`${estilos.tab} ${aba === "usuarios" ? estilos.tabAtiva : ""}`}
            onClick={() => setAba("usuarios")}
          >
            Usuários
          </button>
        )}
      </div>

      {aba === "usuarios" && ehAdmin ? <AbaUsuarios /> : <AbaPerfil />}
    </div>
  );
}

function AbaPerfil() {
  const { usuario: usuarioLogado, sair, atualizarUsuario } = useAuth();
  const navigate = useNavigate();
  const { notificar } = useToast();

  const [nome, setNome] = useState(usuarioLogado?.nome ?? "");
  const [email, setEmail] = useState(usuarioLogado?.email ?? "");
  const [senhaPerfil, setSenhaPerfil] = useState("");
  const [salvandoPerfil, setSalvandoPerfil] = useState(false);

  const [senhaAtual, setSenhaAtual] = useState("");
  const [novaSenha, setNovaSenha] = useState("");
  const [confirmarSenha, setConfirmarSenha] = useState("");
  const [alterandoSenha, setAlterandoSenha] = useState(false);

  if (!usuarioLogado) return null;
  const usuario = usuarioLogado;
  // Trocar o e-mail exige a senha atual (o backend recusa sem ela); só o
  // nome, não.
  const trocandoEmail = email.trim().toLowerCase() !== usuario.email.toLowerCase();

  async function handleSalvarPerfil(evento: FormEvent) {
    evento.preventDefault();
    setSalvandoPerfil(true);
    try {
      const atualizado = await atualizarPerfil({
        nome: nome.trim(),
        email: email.trim(),
        ...(trocandoEmail ? { senha_atual: senhaPerfil } : {}),
      });
      atualizarUsuario(atualizado);
      setSenhaPerfil("");
      notificar("Dados da conta atualizados com sucesso.", "sucesso");
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setSalvandoPerfil(false);
    }
  }

  async function handleAlterarSenha(evento: FormEvent) {
    evento.preventDefault();
    if (novaSenha.length < 8) {
      notificar("A nova senha precisa ter no mínimo 8 caracteres.", "erro");
      return;
    }
    if (novaSenha !== confirmarSenha) {
      notificar("A confirmação não bate com a nova senha.", "erro");
      return;
    }

    setAlterandoSenha(true);
    try {
      // O backend confere a senha atual (400 "Senha atual incorreta.").
      await alterarSenha(senhaAtual, novaSenha);
      notificar("Senha alterada com sucesso.", "sucesso");
      setSenhaAtual("");
      setNovaSenha("");
      setConfirmarSenha("");
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setAlterandoSenha(false);
    }
  }

  function handleSairDaConta() {
    sair();
    navigate("/login");
  }

  return (
    <div className={estilos.colunaFormulario}>
      <Card>
        <form onSubmit={handleSalvarPerfil} className={estilos.formCard}>
          <p className={estilos.tituloCard}>Dados da conta</p>
          <CampoTexto rotulo="Nome completo" value={nome} onChange={(e) => setNome(e.target.value)} required />
          <CampoTexto
            rotulo="E-mail"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          {trocandoEmail && (
            <CampoTexto
              rotulo="Senha atual (para confirmar a troca de e-mail)"
              type="password"
              value={senhaPerfil}
              onChange={(e) => setSenhaPerfil(e.target.value)}
              required
            />
          )}
          <div className={estilos.papelAcesso}>
            <div className={estilos.papelLinha}>
              <span className={estilos.papelRotulo}>Papel de acesso</span>
              <Badge status={BADGE_PAPEL[usuario.role]} rotulo={ROTULO_PAPEL[usuario.role]} />
            </div>
            <p className={estilos.papelAjuda}>Só um superadministrador pode alterar papéis de acesso.</p>
          </div>
          <div className={estilos.rodapeCard}>
            <Botao type="submit" disabled={salvandoPerfil}>
              {salvandoPerfil ? "Salvando..." : "Salvar alterações"}
            </Botao>
          </div>
        </form>
      </Card>

      <Card>
        <form onSubmit={handleAlterarSenha} className={estilos.formCard}>
          <p className={estilos.tituloCard}>Alterar senha</p>
          <CampoTexto
            rotulo="Senha atual"
            type="password"
            value={senhaAtual}
            onChange={(e) => setSenhaAtual(e.target.value)}
            required
          />
          <CampoTexto
            rotulo="Nova senha"
            type="password"
            value={novaSenha}
            onChange={(e) => setNovaSenha(e.target.value)}
            required
          />
          <CampoTexto
            rotulo="Confirmar nova senha"
            type="password"
            value={confirmarSenha}
            onChange={(e) => setConfirmarSenha(e.target.value)}
            required
          />
          <p className={estilos.textoAjuda}>Mínimo de 8 caracteres.</p>
          <div className={estilos.rodapeCard}>
            <Botao type="submit" disabled={alterandoSenha}>
              {alterandoSenha ? "Alterando..." : "Alterar senha"}
            </Botao>
          </div>
        </form>
      </Card>

      <Card>
        <div className={estilos.formCard}>
          <p className={estilos.tituloCard}>Sessão</p>
          <p className={estilos.textoAjuda}>Sua sessão expira automaticamente 1 hora após o login.</p>
          <div className={estilos.rodapeCard}>
            <Botao variante="secundario" onClick={handleSairDaConta}>
              Sair da conta
            </Botao>
          </div>
        </div>
      </Card>
    </div>
  );
}

type AcaoConfirmada = "bloquear" | "desbloquear" | "senha";

function AbaUsuarios() {
  const { usuario: usuarioLogado } = useAuth();
  const ehSuper = ehSuperadministrador(usuarioLogado?.role);
  const { notificar } = useToast();
  const queryClient = useQueryClient();

  const [roleFiltro, setRoleFiltro] = useState<RoleUsuario | "">("");
  const [statusFiltro, setStatusFiltro] = useState<StatusCadastro | "">("");
  const [buscaDigitada, setBuscaDigitada] = useState("");
  const [busca, setBusca] = useState("");
  const [offset, setOffset] = useState(0);
  const [editandoPapel, setEditandoPapel] = useState<UsuarioAdmin | null>(null);
  const [confirmando, setConfirmando] = useState<{ acao: AcaoConfirmada; usuario: UsuarioAdmin } | null>(null);
  const [executando, setExecutando] = useState(false);
  // A senha gerada vive só aqui e some ao fechar o modal: o backend não a
  // devolve de novo.
  const [senhaGerada, setSenhaGerada] = useState<{ usuario: UsuarioAdmin; senha: string } | null>(null);

  useEffect(() => {
    const temporizador = setTimeout(() => setBusca(buscaDigitada), 400);
    return () => clearTimeout(temporizador);
  }, [buscaDigitada]);

  const usuarios = useQuery({
    queryKey: ["usuarios", roleFiltro, statusFiltro, busca, offset],
    queryFn: () =>
      listarUsuarios({
        role: roleFiltro || undefined,
        statusCadastro: statusFiltro || undefined,
        busca: busca || undefined,
        limit: LIMITE_USUARIOS,
        offset,
      }),
  });

  async function invalidar() {
    await queryClient.invalidateQueries({ queryKey: ["usuarios"] });
  }

  async function handleConfirmar() {
    if (!confirmando) return;
    const { acao, usuario: alvo } = confirmando;
    setExecutando(true);
    try {
      if (acao === "senha") {
        const resultado = await redefinirSenhaUsuario(alvo.id);
        setSenhaGerada({ usuario: alvo, senha: resultado.senha_temporaria });
      } else if (acao === "bloquear") {
        await bloquearUsuario(alvo.id);
        notificar("Usuário bloqueado com sucesso.", "sucesso");
      } else {
        await desbloquearUsuario(alvo.id);
        notificar("Usuário desbloqueado com sucesso.", "sucesso");
      }
      setConfirmando(null);
      await invalidar();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setExecutando(false);
    }
  }

  const colunas: ColunaTabela<UsuarioAdmin>[] = [
    { chave: "nome", titulo: "Nome", renderizar: (u) => u.nome },
    { chave: "email", titulo: "E-mail", renderizar: (u) => u.email },
    {
      chave: "role",
      titulo: "Papel",
      renderizar: (u) => (
        <Badge status={BADGE_PAPEL[u.role]} rotulo={ROTULO_PAPEL[u.role]} />
      ),
    },
    {
      chave: "status_cadastro",
      titulo: "Status",
      renderizar: (u) => (
        <span className={estilos.statusCelula}>
          <Badge status={STATUS_PARA_BADGE[u.status_cadastro]} rotulo={STATUS_PARA_ROTULO[u.status_cadastro]} />
          {u.bloqueado && <Badge status="erro" rotulo="Bloqueado" />}
        </span>
      ),
    },
    {
      chave: "criado_em",
      titulo: "Cadastrado em",
      renderizar: (u) => new Date(u.criado_em).toLocaleDateString("pt-BR"),
    },
    {
      chave: "acoes",
      titulo: "Ações",
      renderizar: (u) => {
        // Nenhuma ação sobre a própria conta (o backend também recusa).
        if (u.id === usuarioLogado?.id) return null;
        const bloqueavel = u.status_cadastro === "aprovado" && podeBloquear(usuarioLogado?.role, u.role);
        // Superadmin não altera papel nem senha de outro superadmin.
        const gerenciavel = ehSuper && u.role !== "superadministrador";
        return (
          <div className={estilos.acoes}>
            {gerenciavel && (
              <button
                type="button"
                className={estilos.acaoNeutra}
                title="Alterar papel de acesso"
                onClick={() => setEditandoPapel(u)}
              >
                ✎
              </button>
            )}
            {bloqueavel && (
              <button
                type="button"
                className={estilos.acaoNeutra}
                title={u.bloqueado ? "Desbloquear usuário" : "Bloquear usuário"}
                onClick={() => setConfirmando({ acao: u.bloqueado ? "desbloquear" : "bloquear", usuario: u })}
              >
                {u.bloqueado ? "✓" : "⊘"}
              </button>
            )}
            {gerenciavel && (
              <button
                type="button"
                className={estilos.acaoNeutra}
                title="Redefinir senha"
                onClick={() => setConfirmando({ acao: "senha", usuario: u })}
              >
                ⚿
              </button>
            )}
          </div>
        );
      },
    },
  ];

  return (
    <>
      <div className={estilos.barraFiltros}>
        <div className={estilos.filtros}>
          <Select
            valor={roleFiltro}
            opcoes={OPCOES_ROLE}
            onMudar={(valor) => {
              setRoleFiltro(valor);
              setOffset(0);
            }}
            rotuloAria="Filtrar por papel"
          />
          <Select
            valor={statusFiltro}
            opcoes={OPCOES_STATUS}
            onMudar={(valor) => {
              setStatusFiltro(valor);
              setOffset(0);
            }}
            rotuloAria="Filtrar por status"
          />
        </div>
        <input
          type="search"
          className={estilos.campoBusca}
          placeholder="Buscar por nome ou e-mail"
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
          linhas={usuarios.data?.itens ?? []}
          chaveLinha={(linha) => linha.id}
          vazio="Nenhum usuário encontrado com esses filtros."
        />
        {usuarios.data && (
          <Paginacao offset={offset} limite={LIMITE_USUARIOS} total={usuarios.data.total} onMudar={setOffset} />
        )}
      </Card>

      {editandoPapel && (
        <ModalAlterarPapel
          usuario={editandoPapel}
          onFechar={() => setEditandoPapel(null)}
          onSalvo={async () => {
            setEditandoPapel(null);
            notificar("Papel de acesso alterado com sucesso.", "sucesso");
            await invalidar();
          }}
        />
      )}

      {confirmando && (
        <ModalConfirmarAcao
          acao={confirmando.acao}
          usuario={confirmando.usuario}
          executando={executando}
          onFechar={() => setConfirmando(null)}
          onConfirmar={handleConfirmar}
        />
      )}

      {senhaGerada && (
        <ModalSenhaGerada
          usuario={senhaGerada.usuario}
          senha={senhaGerada.senha}
          onFechar={() => setSenhaGerada(null)}
        />
      )}
    </>
  );
}

const TEXTO_CONFIRMACAO: Record<AcaoConfirmada, { titulo: string; descricao: string; botao: string }> = {
  bloquear: {
    titulo: "Bloquear usuário",
    descricao: "O usuário perde o acesso na hora, inclusive nas sessões já abertas.",
    botao: "Bloquear",
  },
  desbloquear: {
    titulo: "Desbloquear usuário",
    descricao: "O usuário volta a conseguir entrar no sistema.",
    botao: "Desbloquear",
  },
  senha: {
    titulo: "Redefinir senha",
    descricao:
      "Uma senha nova de 8 caracteres será gerada e mostrada uma única vez. A senha atual deixa de valer.",
    botao: "Gerar nova senha",
  },
};

interface ModalConfirmarAcaoProps {
  acao: AcaoConfirmada;
  usuario: UsuarioAdmin;
  executando: boolean;
  onFechar: () => void;
  onConfirmar: () => void;
}

function ModalConfirmarAcao({ acao, usuario, executando, onFechar, onConfirmar }: ModalConfirmarAcaoProps) {
  const texto = TEXTO_CONFIRMACAO[acao];
  return (
    <Modal aberto onFechar={onFechar} titulo={texto.titulo}>
      <div className={estilos.formModal}>
        <p className={estilos.nomeUsuarioModal}>
          {usuario.nome} ({usuario.email})
        </p>
        <p className={estilos.textoAjuda}>{texto.descricao}</p>
        <p className={estilos.textoAjuda}>Esta ação é registrada no log de auditoria.</p>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao type="button" disabled={executando} onClick={onConfirmar}>
            {executando ? "Aguarde..." : texto.botao}
          </Botao>
        </div>
      </div>
    </Modal>
  );
}

interface ModalSenhaGeradaProps {
  usuario: UsuarioAdmin;
  senha: string;
  onFechar: () => void;
}

function ModalSenhaGerada({ usuario, senha, onFechar }: ModalSenhaGeradaProps) {
  const { notificar } = useToast();

  async function handleCopiar() {
    try {
      await navigator.clipboard.writeText(senha);
      notificar("Senha copiada.", "sucesso");
    } catch {
      notificar("Não foi possível copiar. Selecione a senha e copie manualmente.", "erro");
    }
  }

  return (
    <Modal aberto onFechar={onFechar} titulo="Nova senha gerada" fecharSoPorBotao>
      <div className={estilos.formModal}>
        <p className={estilos.nomeUsuarioModal}>
          {usuario.nome} ({usuario.email})
        </p>
        <code className={estilos.senhaGerada}>{senha}</code>
        <p className={estilos.textoAjuda}>
          Repasse a senha ao usuário por um canal seguro. Ela não será exibida novamente.
        </p>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={handleCopiar}>
            Copiar
          </Botao>
          <Botao type="button" onClick={onFechar}>
            Fechar
          </Botao>
        </div>
      </div>
    </Modal>
  );
}

interface ModalAlterarPapelProps {
  usuario: UsuarioAdmin;
  onFechar: () => void;
  onSalvo: () => void;
}

function ModalAlterarPapel({ usuario, onFechar, onSalvo }: ModalAlterarPapelProps) {
  const { notificar } = useToast();
  const [papel, setPapel] = useState<RoleUsuario>(usuario.role);
  const [salvando, setSalvando] = useState(false);

  async function handleSubmit(evento: FormEvent) {
    evento.preventDefault();
    setSalvando(true);
    try {
      await editarPapelUsuario(usuario.id, papel);
      onSalvo();
    } catch (excecao) {
      notificar(excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.", "erro");
    } finally {
      setSalvando(false);
    }
  }

  return (
    <Modal aberto onFechar={onFechar} titulo="Alterar papel de acesso">
      <form onSubmit={handleSubmit} className={estilos.formModal}>
        <p className={estilos.nomeUsuarioModal}>{usuario.nome}</p>
        <select
          className={estilos.selectNativo}
          value={papel}
          onChange={(evento) => setPapel(evento.target.value as RoleUsuario)}
        >
          <option value="comum">Comum</option>
          <option value="administrador">Administrador</option>
          <option value="superadministrador">Superadministrador</option>
        </select>
        <p className={estilos.textoAjuda}>Esta alteração é registrada no log de auditoria.</p>
        <div className={estilos.acoesModal}>
          <Botao type="button" variante="secundario" onClick={onFechar}>
            Cancelar
          </Botao>
          <Botao type="submit" disabled={salvando}>
            {salvando ? "Salvando..." : "Confirmar"}
          </Botao>
        </div>
      </form>
    </Modal>
  );
}
