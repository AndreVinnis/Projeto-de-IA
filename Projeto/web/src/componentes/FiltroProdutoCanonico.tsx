import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { listarCanonicos } from "../api/produtos";
import estilos from "./FiltroProdutoCanonico.module.css";

const LIMITE_SUGESTOES = 20;
const ESPERA_DIGITACAO_MS = 300;

interface FiltroProdutoCanonicoProps {
  casoId: number;
  /** Produto filtrado no momento; undefined = todos. */
  valorId: number | undefined;
  /** Nome do produto de `valorId`, quando quem chama já sabe (senão mostra "Produto #id"). */
  nomeValor?: string;
  onMudar: (produtoCanonicoId: number | undefined) => void;
  rotuloAria: string;
  /** Texto da opção que limpa o filtro. */
  rotuloTodos?: string;
}

interface Opcao {
  id: number | undefined;
  nome: string;
}

/**
 * Filtro de produto canônico com busca: o usuário digita parte do nome e a
 * lista traz os canônicos do caso que contêm o texto (busca no backend, até 20
 * por vez). Sem texto, mostra os primeiros do caso. A primeira opção sempre
 * limpa o filtro.
 */
export function FiltroProdutoCanonico({
  casoId,
  valorId,
  nomeValor,
  onMudar,
  rotuloAria,
  rotuloTodos = "Todos os produtos",
}: FiltroProdutoCanonicoProps) {
  const idLista = useId();
  const raiz = useRef<HTMLDivElement>(null);
  const [aberto, setAberto] = useState(false);
  const [texto, setTexto] = useState("");
  const [busca, setBusca] = useState("");
  const [destaque, setDestaque] = useState(0);
  const [nomeEscolhido, setNomeEscolhido] = useState<string | undefined>(undefined);

  useEffect(() => {
    const id = setTimeout(() => setBusca(texto.trim()), ESPERA_DIGITACAO_MS);
    return () => clearTimeout(id);
  }, [texto]);

  useEffect(() => {
    if (!aberto) return;
    function aoClicarFora(evento: MouseEvent) {
      if (raiz.current && !raiz.current.contains(evento.target as Node)) setAberto(false);
    }
    document.addEventListener("mousedown", aoClicarFora);
    return () => document.removeEventListener("mousedown", aoClicarFora);
  }, [aberto]);

  const sugestoes = useQuery({
    queryKey: ["filtro-produto-canonico", casoId, busca],
    queryFn: () => listarCanonicos({ clienteCasoId: casoId, busca: busca || undefined, limit: LIMITE_SUGESTOES }),
    enabled: aberto && Number.isFinite(casoId),
    staleTime: 30000,
  });

  const opcoes: Opcao[] = [
    { id: undefined, nome: rotuloTodos },
    ...(sugestoes.data?.itens ?? []).map((canonico) => ({ id: canonico.id, nome: canonico.nome_canonico })),
  ];

  useEffect(() => setDestaque(0), [busca, aberto]);

  const nomeAtual =
    valorId === undefined ? rotuloTodos : (nomeEscolhido ?? nomeValor ?? `Produto #${valorId}`);

  function escolher(opcao: Opcao) {
    setNomeEscolhido(opcao.id === undefined ? undefined : opcao.nome);
    setAberto(false);
    setTexto("");
    onMudar(opcao.id);
  }

  function aoTeclar(evento: KeyboardEvent<HTMLInputElement>) {
    if (evento.key === "ArrowDown") {
      evento.preventDefault();
      setAberto(true);
      setDestaque((atual) => Math.min(atual + 1, opcoes.length - 1));
    } else if (evento.key === "ArrowUp") {
      evento.preventDefault();
      setDestaque((atual) => Math.max(atual - 1, 0));
    } else if (evento.key === "Enter") {
      if (aberto && opcoes[destaque]) {
        evento.preventDefault();
        escolher(opcoes[destaque]);
      }
    } else if (evento.key === "Escape") {
      setAberto(false);
      setTexto("");
    }
  }

  return (
    <div className={estilos.raiz} ref={raiz}>
      <div className={estilos.campoLinha}>
        <input
          className={estilos.campo}
          role="combobox"
          aria-label={rotuloAria}
          aria-expanded={aberto}
          aria-controls={idLista}
          aria-autocomplete="list"
          placeholder={aberto ? "Digite parte do nome..." : nomeAtual}
          value={aberto ? texto : nomeAtual}
          onFocus={() => setAberto(true)}
          onChange={(evento) => {
            setTexto(evento.target.value);
            setAberto(true);
          }}
          onKeyDown={aoTeclar}
        />
        {valorId !== undefined && !aberto && (
          <button
            type="button"
            className={estilos.limpar}
            aria-label="Limpar filtro de produto"
            onClick={() => escolher({ id: undefined, nome: rotuloTodos })}
          >
            ×
          </button>
        )}
      </div>
      {aberto && (
        <ul className={estilos.lista} id={idLista} role="listbox">
          {opcoes.map((opcao, indice) => (
            <li
              key={opcao.id ?? "todos"}
              role="option"
              aria-selected={opcao.id === valorId}
              className={[
                estilos.opcao,
                indice === destaque ? estilos.destacada : "",
                opcao.id === valorId ? estilos.selecionada : "",
              ]
                .filter(Boolean)
                .join(" ")}
              onMouseEnter={() => setDestaque(indice)}
              onMouseDown={(evento) => {
                evento.preventDefault(); // não tira o foco antes do clique
                escolher(opcao);
              }}
            >
              {opcao.nome}
            </li>
          ))}
          {sugestoes.isFetching && <li className={estilos.estado}>Buscando...</li>}
          {!sugestoes.isFetching && sugestoes.data && sugestoes.data.itens.length === 0 && (
            <li className={estilos.estado}>Nenhum produto com esse nome.</li>
          )}
          {!sugestoes.isFetching && sugestoes.data && sugestoes.data.total > sugestoes.data.itens.length && (
            <li className={estilos.estado}>
              Mostrando {sugestoes.data.itens.length} de {sugestoes.data.total}. Digite mais para refinar.
            </li>
          )}
          {sugestoes.isError && <li className={estilos.estado}>Erro ao buscar produtos.</li>}
        </ul>
      )}
    </div>
  );
}
