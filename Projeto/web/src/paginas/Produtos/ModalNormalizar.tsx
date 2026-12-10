import { useState, type KeyboardEvent } from "react";
import { Botao } from "../../componentes/Botao";
import { Modal } from "../../componentes/Modal";
import estilos from "./ModalNormalizar.module.css";

// Mesmos tetos do backend (app/contagem/filtro_nomes.py): a validação de
// verdade é a dele (422), aqui é só para avisar antes de enviar.
const MAX_NOMES = 50;
const TAMANHO_MAX_NOME = 200;

/** Forma usada só para não deixar o mesmo nome entrar duas vezes na lista
 * ("Cabo 2,5mm" e "CABO 2.5 MM"). O backend deduplica de novo, com a regra completa. */
function chaveNome(nome: string): string {
  return nome
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toUpperCase()
    .replace(/(\d)[.,](\d)/g, "$1.$2")
    .replace(/(\d)\s+([A-Z])/g, "$1$2")
    .replace(/[^0-9A-Z.]+/g, " ")
    .trim()
    .replace(/\s+/g, " ");
}

interface ModalNormalizarProps {
  aberto: boolean;
  enviando: boolean;
  onFechar: () => void;
  /** `null` = normalizar todos os pendentes, sem filtro por nome. */
  onNormalizar: (nomes: string[] | null) => void;
}

export function ModalNormalizar({ aberto, enviando, onFechar, onNormalizar }: ModalNormalizarProps) {
  const [digitado, setDigitado] = useState("");
  const [nomes, setNomes] = useState<string[]>([]);
  const [todos, setTodos] = useState(false);
  const [aviso, setAviso] = useState<string | null>(null);

  function adicionar() {
    const nome = digitado.trim();
    if (!nome) return;
    if (nome.length > TAMANHO_MAX_NOME) {
      setAviso(`Cada nome pode ter no máximo ${TAMANHO_MAX_NOME} caracteres.`);
      return;
    }
    if (!chaveNome(nome)) {
      setAviso("Digite um nome com letras ou números.");
      return;
    }
    if (nomes.some((existente) => chaveNome(existente) === chaveNome(nome))) {
      setAviso(`"${nome}" já está na lista.`);
      return;
    }
    if (nomes.length >= MAX_NOMES) {
      setAviso(`A lista aceita no máximo ${MAX_NOMES} nomes.`);
      return;
    }
    setNomes([...nomes, nome]);
    setDigitado("");
    setAviso(null);
  }

  function remover(indice: number) {
    setNomes(nomes.filter((_, i) => i !== indice));
    setAviso(null);
  }

  function aoTeclar(evento: KeyboardEvent<HTMLInputElement>) {
    if (evento.key === "Enter") {
      evento.preventDefault();
      adicionar();
    }
  }

  const podeNormalizar = !enviando && (todos || nomes.length > 0);
  const dica = todos
    ? "Todos os itens pendentes do caso serão avaliados."
    : nomes.length > 0
      ? `${nomes.length} produto(s) selecionado(s)`
      : 'Adicione ao menos um produto ou marque "Normalizar todos os produtos".';

  return (
    <Modal
      aberto={aberto}
      onFechar={onFechar}
      titulo="Normalizar produtos pendentes"
      descricao="Escolha quais produtos deste caso serão enviados para a normalização. Os itens fora da seleção continuam pendentes."
    >
      <div className={[estilos.bloco, todos ? estilos.desabilitado : ""].filter(Boolean).join(" ")}>
        <label htmlFor="nome-produto-normalizar" className={estilos.rotulo}>
          Produtos a normalizar
        </label>
        <div className={estilos.linhaCampo}>
          <input
            id="nome-produto-normalizar"
            className={estilos.campo}
            value={digitado}
            onChange={(evento) => setDigitado(evento.target.value)}
            onKeyDown={aoTeclar}
            placeholder="Digite o nome do produto e pressione Enter"
            maxLength={TAMANHO_MAX_NOME + 1}
            disabled={todos}
            autoComplete="off"
          />
          <Botao type="button" onClick={adicionar} disabled={todos || !digitado.trim()}>
            OK
          </Botao>
        </div>
        <span className={aviso && !todos ? estilos.aviso : estilos.ajuda} role={aviso ? "alert" : undefined}>
          {todos
            ? 'Campo desabilitado: a opção "Normalizar todos os produtos" está marcada.'
            : (aviso ?? "Pressione Enter ou clique em OK para adicionar. Adicione quantos produtos quiser.")}
        </span>
      </div>

      <div className={[estilos.bloco, todos ? estilos.desabilitado : ""].filter(Boolean).join(" ")}>
        <div className={estilos.tituloLista}>
          <span>Produtos adicionados</span>
          <span className={nomes.length > 0 ? estilos.contadorAtivo : estilos.contador}>{nomes.length}</span>
        </div>
        {nomes.length === 0 ? (
          <div className={estilos.listaVazia}>
            Nenhum produto adicionado. Digite um nome acima ou marque "Normalizar todos os produtos".
          </div>
        ) : (
          <ul className={estilos.lista}>
            {nomes.map((nome, indice) => (
              <li key={chaveNome(nome)} className={estilos.produto}>
                <span className={estilos.nomeProduto}>{nome}</span>
                <button
                  type="button"
                  className={estilos.remover}
                  onClick={() => remover(indice)}
                  disabled={todos}
                  aria-label={`Remover ${nome}`}
                  title="Remover"
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <label className={[estilos.opcaoTodos, todos ? estilos.opcaoTodosMarcada : ""].filter(Boolean).join(" ")}>
        <input type="checkbox" checked={todos} onChange={(evento) => setTodos(evento.target.checked)} />
        <span className={estilos.textosOpcao}>
          <strong>Normalizar todos os produtos</strong>
          <span>Envia todos os itens pendentes do caso, sem filtrar por nome de produto.</span>
        </span>
      </label>

      <div className={estilos.avisoFiltro}>
        Antes do envio, cada item pendente passa por um filtro por semelhança de nome. Os parecidos com algum
        produto da lista seguem para a normalização, e os demais ficam retidos.
      </div>

      <div className={estilos.rodape}>
        <span className={!todos && nomes.length === 0 ? estilos.dicaPendente : estilos.dica}>{dica}</span>
        <Botao type="button" variante="secundario" onClick={onFechar}>
          Cancelar
        </Botao>
        <Botao type="button" disabled={!podeNormalizar} onClick={() => onNormalizar(todos ? null : nomes)}>
          Normalizar
        </Botao>
      </div>
    </Modal>
  );
}
