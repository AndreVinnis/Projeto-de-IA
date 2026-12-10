import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ErroApi } from "../../api/cliente";
import {
  UNIDADES_ALVO,
  alterarRegra,
  criarRegra,
  listarItensDoGrupo,
  preverRegra,
  type CamposRegra,
  type ContadorModo,
  type EscopoRegra,
  type GrupoQuantidade,
  type OrigemPeso,
  type PreviaRegra,
  type RegraConversao,
  type UnidadeAlvo,
} from "../../api/quantidade";
import { Botao } from "../../componentes/Botao";
import { CampoTexto } from "../../componentes/CampoTexto";
import { Modal } from "../../componentes/Modal";
import { Select, type OpcaoSelect } from "../../componentes/Select";
import { formatarDecimal } from "../../utilitarios/formatarDecimal";
import {
  ROTULO_CONTADOR_MODO,
  ROTULO_ESCOPO,
  ROTULO_ORIGEM_PESO,
  ROTULO_UNIDADE_ALVO,
  descreverRegra,
  ehFamiliaQuilo,
  regraDaAssinatura,
} from "./regraUtil";
import estilos from "./NormalizacaoQuantidade.module.css";

interface ModalRegraProps {
  casoId: number;
  titulo: string;
  inicial: CamposRegra;
  /** Grupo de origem: dá os escopos permitidos e os itens para a regra de escopo item. */
  grupo?: GrupoQuantidade;
  /** Escolhido previamente para a regra de escopo item (vindo da lista de itens). */
  itemFixo?: { id: number; descricao: string | null };
  /** Regra a alterar: grava via /alterar (desativa a antiga e cria a nova). */
  regraAlterar?: RegraConversao;
  /** Só administrador grava; os demais podem simular a prévia. */
  podeGravar: boolean;
  onFechar: () => void;
  onGravado: () => void;
}

const OPCOES_CONTADOR: OpcaoSelect<ContadorModo>[] = (Object.keys(ROTULO_CONTADOR_MODO) as ContadorModo[]).map(
  (valor) => ({ valor, rotulo: ROTULO_CONTADOR_MODO[valor] })
);
const OPCOES_ORIGEM: OpcaoSelect<OrigemPeso>[] = (Object.keys(ROTULO_ORIGEM_PESO) as OrigemPeso[]).map((valor) => ({
  valor,
  rotulo: ROTULO_ORIGEM_PESO[valor],
}));
const OPCOES_ALVO: OpcaoSelect<UnidadeAlvo>[] = UNIDADES_ALVO.map((valor) => ({
  valor,
  rotulo: ROTULO_UNIDADE_ALVO[valor],
}));

function decimalOuNulo(texto: string): string | null {
  const limpo = texto.trim().replace(",", ".");
  return limpo === "" ? null : limpo;
}

function mensagemDe(excecao: unknown): string {
  return excecao instanceof ErroApi ? excecao.message : "Erro de comunicação com a API.";
}

export function ModalRegra({
  casoId,
  titulo,
  inicial,
  grupo,
  itemFixo,
  regraAlterar,
  podeGravar,
  onFechar,
  onGravado,
}: ModalRegraProps) {
  const [campos, setCampos] = useState<CamposRegra>({
    ...inicial,
    item_nota_id: itemFixo?.id ?? inicial.item_nota_id,
  });
  const [pesoTexto, setPesoTexto] = useState((inicial.peso_kg_fixo ?? "").replace(".", ","));
  const [unidadesTexto, setUnidadesTexto] = useState((inicial.unidades_por_embalagem ?? "").replace(".", ","));
  const [previa, setPrevia] = useState<{ chave: string; dados: PreviaRegra } | null>(null);
  const [erro, setErro] = useState<string | null>(null);

  const escoposPermitidos: EscopoRegra[] = useMemo(() => {
    if (regraAlterar) return [regraAlterar.escopo];
    const lista: EscopoRegra[] = [];
    if (grupo?.assinatura.produto_canonico_id) lista.push("produto_unidade");
    lista.push("caso_unidade", "item");
    if (!lista.includes(inicial.escopo)) lista.push(inicial.escopo);
    return lista;
  }, [grupo, inicial.escopo, regraAlterar]);

  const precisaEscolherItem = campos.escopo === "item" && !itemFixo && !regraAlterar && !!grupo;
  const itensDoGrupo = useQuery({
    queryKey: ["quantidade-itens-regra", casoId, grupo?.assinatura],
    queryFn: () => listarItensDoGrupo(casoId, grupo!.assinatura, { limit: 200, offset: 0 }),
    enabled: precisaEscolherItem,
  });
  // O item da regra: o fixo, o escolhido ou o primeiro do grupo.
  const itemId =
    campos.escopo !== "item"
      ? null
      : (campos.item_nota_id ?? itemFixo?.id ?? (precisaEscolherItem ? (itensDoGrupo.data?.itens[0]?.item_id ?? null) : null));

  const efetivos: CamposRegra = {
    ...campos,
    item_nota_id: itemId,
    peso_kg_fixo: campos.origem_peso === "fixo" ? decimalOuNulo(pesoTexto) : null,
    unidades_por_embalagem: campos.usar_contador ? null : decimalOuNulo(unidadesTexto),
    contador: campos.contador_modo === "exato" ? campos.contador : null,
    observacao: campos.observacao?.trim() ? campos.observacao.trim() : null,
    familia_unidade: campos.familia_unidade?.trim() ? campos.familia_unidade.trim().toUpperCase() : null,
    produto_canonico_id: campos.escopo === "produto_unidade" ? campos.produto_canonico_id : null,
  };
  const chaveAtual = JSON.stringify(efetivos);
  const previaAtual = previa && previa.chave === chaveAtual ? previa.dados : null;

  function alterar(parcial: Partial<CamposRegra>) {
    setCampos((atual) => ({ ...atual, ...parcial }));
    setErro(null);
  }

  const mutPrevia = useMutation({
    mutationFn: (enviar: CamposRegra) => preverRegra(casoId, enviar, regraAlterar?.id),
    onSuccess: (dados, enviar) => setPrevia({ chave: JSON.stringify(enviar), dados }),
    onError: (excecao) => setErro(mensagemDe(excecao)),
  });

  const mutGravar = useMutation({
    mutationFn: (enviar: CamposRegra) => (regraAlterar ? alterarRegra(regraAlterar.id, enviar) : criarRegra(casoId, enviar)),
    onSuccess: () => onGravado(),
    onError: (excecao) => setErro(mensagemDe(excecao)),
  });

  function handlePrevia() {
    setErro(null);
    mutPrevia.mutate(efetivos);
  }

  const escopoItem = campos.escopo === "item";
  const quilo = ehFamiliaQuilo(efetivos.familia_unidade);

  return (
    <Modal
      aberto
      onFechar={onFechar}
      titulo={titulo}
      tamanho="largo"
      fecharSoPorBotao
      descricao="Confira a prévia antes de gravar: ela mostra o que muda na contagem sem alterar nada."
    >
      <div className={estilos.formRegra}>
        <div className={estilos.campoSelect}>
          <span className={estilos.rotuloCampo}>Escopo</span>
          <Select
            valor={campos.escopo}
            opcoes={escoposPermitidos.map((valor) => ({ valor, rotulo: ROTULO_ESCOPO[valor] }))}
            onMudar={(escopo) => {
              const base = grupo ? regraDaAssinatura(grupo.assinatura, escopo, campos.unidade_alvo) : null;
              alterar({
                escopo,
                produto_canonico_id: base?.produto_canonico_id ?? null,
                familia_unidade: base ? base.familia_unidade : campos.familia_unidade,
                contador_modo: base ? base.contador_modo : campos.contador_modo,
                contador: base ? base.contador : campos.contador,
              });
            }}
            rotuloAria="Escopo da regra"
          />
          <span className={estilos.nota}>
            {escopoItem
              ? "Vale só para o item escolhido."
              : campos.escopo === "produto_unidade"
                ? `Vale para todos os itens de ${grupo?.produto ?? "este produto"} com a mesma unidade comercial.`
                : "Vale para os itens do caso com essa unidade comercial que a conversão automática deixaria de fora."}
          </span>
        </div>

        {escopoItem && (
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Item</span>
            {itemFixo || regraAlterar ? (
              <span>{itemFixo?.descricao ?? regraAlterar?.item_descricao ?? `Item ${itemId}`}</span>
            ) : (
              <select
                className={estilos.selectNativo}
                aria-label="Item da regra"
                value={itemId ?? ""}
                onChange={(evento) => alterar({ item_nota_id: Number(evento.target.value) })}
              >
                {(itensDoGrupo.data?.itens ?? []).map((item) => (
                  <option key={item.item_id} value={item.item_id}>
                    {`Nota ${item.numero_nota ?? item.nota_id}: ${item.descricao_original ?? ""}`}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}

        {!escopoItem && (
          <CampoTexto
            rotulo="Família da unidade (FD, CX, PCT...)"
            value={campos.familia_unidade ?? ""}
            onChange={(evento) => alterar({ familia_unidade: evento.target.value })}
            maxLength={20}
          />
        )}

        {!escopoItem && (
          <div className={estilos.campoSelect}>
            <span className={estilos.rotuloCampo}>Contador colado na unidade</span>
            <Select
              valor={campos.contador_modo}
              opcoes={OPCOES_CONTADOR}
              onMudar={(contador_modo) =>
                alterar({ contador_modo, usar_contador: contador_modo === "sem" ? false : campos.usar_contador })
              }
              rotuloAria="Modo do contador"
            />
          </div>
        )}

        {!escopoItem && campos.contador_modo === "exato" && (
          <CampoTexto
            rotulo="Contador exato"
            type="number"
            min={1}
            step={1}
            value={campos.contador ?? ""}
            onChange={(evento) => alterar({ contador: evento.target.value ? Number(evento.target.value) : null })}
          />
        )}

        <div className={estilos.campoSelect}>
          <span className={estilos.rotuloCampo}>Unidades por embalagem</span>
          <label className={estilos.checkLinha}>
            <input
              type="checkbox"
              checked={campos.usar_contador}
              disabled={!escopoItem && campos.contador_modo === "sem"}
              onChange={(evento) => alterar({ usar_contador: evento.target.checked })}
            />
            Usar o número colado na unidade (FD10 = 10)
          </label>
          <CampoTexto
            rotulo="Ou informe o número"
            placeholder="ex.: 12"
            inputMode="decimal"
            disabled={campos.usar_contador}
            value={unidadesTexto}
            onChange={(evento) => {
              setUnidadesTexto(evento.target.value);
              setErro(null);
            }}
          />
        </div>

        <div className={estilos.campoSelect}>
          <span className={estilos.rotuloCampo}>Origem do peso</span>
          <Select
            valor={campos.origem_peso}
            opcoes={OPCOES_ORIGEM}
            onMudar={(origem_peso) => alterar({ origem_peso })}
            rotuloAria="Origem do peso"
          />
          {quilo && (
            <span className={estilos.nota}>
              Unidade comercial em quilo: o peso só é necessário para converter em pacotes.
            </span>
          )}
        </div>

        {campos.origem_peso === "fixo" && (
          <CampoTexto
            rotulo="Peso fixo (kg de uma unidade)"
            inputMode="decimal"
            value={pesoTexto}
            onChange={(evento) => {
              setPesoTexto(evento.target.value);
              setErro(null);
            }}
          />
        )}

        <div className={estilos.campoSelect}>
          <span className={estilos.rotuloCampo}>Unidade alvo</span>
          <Select
            valor={campos.unidade_alvo}
            opcoes={OPCOES_ALVO}
            onMudar={(unidade_alvo) => alterar({ unidade_alvo })}
            rotuloAria="Unidade alvo"
          />
        </div>

        <CampoTexto
          rotulo="Observação (opcional)"
          maxLength={500}
          value={campos.observacao ?? ""}
          onChange={(evento) => alterar({ observacao: evento.target.value })}
        />
      </div>

      <p className={estilos.resumoRegra}>Regra: {descreverRegra(efetivos)}</p>
      {regraAlterar && (
        <p className={estilos.nota}>
          Alterar desativa a regra #{regraAlterar.id} e cria uma nova no lugar. A prévia já considera a #{regraAlterar.id}{" "}
          desativada.
        </p>
      )}

      {erro && (
        <div className={estilos.erro} role="alert">
          {erro}
        </div>
      )}

      {mutPrevia.isPending && <p className={estilos.vazio}>Calculando prévia...</p>}
      {previaAtual && <PreviaDaRegra previa={previaAtual} />}
      {previa && !previaAtual && (
        <p className={estilos.nota}>O formulário mudou depois da prévia: gere a prévia de novo para poder gravar.</p>
      )}

      <div className={estilos.acoesModal}>
        <Botao type="button" variante="secundario" onClick={onFechar}>
          Cancelar
        </Botao>
        <Botao
          type="button"
          variante="secundario"
          onClick={handlePrevia}
          disabled={mutPrevia.isPending || (escopoItem && itemId === null)}
        >
          {previaAtual ? "Atualizar prévia" : "Gerar prévia"}
        </Botao>
        <Botao
          type="button"
          onClick={() => mutGravar.mutate(efetivos)}
          disabled={!podeGravar || !previaAtual || mutGravar.isPending}
          title={
            !podeGravar ? "Só administradores gravam regras." : !previaAtual ? "Gere a prévia antes de gravar." : undefined
          }
        >
          {mutGravar.isPending ? "Gravando..." : regraAlterar ? "Gravar alteração" : "Gravar regra"}
        </Botao>
      </div>
    </Modal>
  );
}

function PreviaDaRegra({ previa }: { previa: PreviaRegra }) {
  return (
    <div className={estilos.previa}>
      <h3 className={estilos.tituloSub}>Prévia (nada foi gravado)</h3>
      {previa.aviso && (
        <p className={estilos.aviso} role="status">
          {previa.aviso}
        </p>
      )}
      <p className={estilos.nota}>
        {previa.itens_com_a_regra} {previa.itens_com_a_regra === 1 ? "item usa" : "itens usam"} esta regra.{" "}
        {previa.itens_alterados} {previa.itens_alterados === 1 ? "item muda" : "itens mudam"}:{" "}
        {previa.resumo.entram_na_conta} entram na conta, {previa.resumo.saem_da_conta} saem e{" "}
        {previa.resumo.mudam_quantidade} mudam de quantidade.
        {previa.itens_sem_calculo > 0 && ` ${previa.itens_sem_calculo} itens ainda sem cálculo ficaram de fora.`}
      </p>
      {previa.itens_alterados === 0 && <p className={estilos.aviso}>Esta regra não altera nenhum item.</p>}

      {previa.totais.length > 0 && (
        <div className={estilos.tabelaWrapper}>
          <table className={estilos.tabela}>
            <thead>
              <tr>
                <th>Produto</th>
                <th>Unid.</th>
                <th className={estilos.numero}>Entradas antes</th>
                <th className={estilos.numero}>Entradas depois</th>
                <th className={estilos.numero}>Vendas antes</th>
                <th className={estilos.numero}>Vendas depois</th>
                <th className={estilos.numero}>Líquido antes</th>
                <th className={estilos.numero}>Líquido depois</th>
              </tr>
            </thead>
            <tbody>
              {previa.totais.map((total) => (
                <tr key={`${total.produto_canonico_id ?? "sem"}|${total.unidade}`}>
                  <td>{total.produto ?? "Sem produto normalizado"}</td>
                  <td>{total.unidade}</td>
                  <td className={estilos.numero}>{formatarDecimal(total.antes.entradas_brutas)}</td>
                  <td className={estilos.numero}>{formatarDecimal(total.depois.entradas_brutas)}</td>
                  <td className={estilos.numero}>{formatarDecimal(total.antes.vendas)}</td>
                  <td className={estilos.numero}>{formatarDecimal(total.depois.vendas)}</td>
                  <td className={estilos.numero}>{formatarDecimal(total.antes.liquido)}</td>
                  <td className={`${estilos.numero} ${estilos.destaque}`}>{formatarDecimal(total.depois.liquido)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {previa.amostra.length > 0 && (
        <>
          <h3 className={estilos.tituloSub}>
            Amostra de itens ({previa.amostra.length} de {previa.itens_alterados})
          </h3>
          <div className={estilos.tabelaWrapper}>
            <table className={estilos.tabela}>
              <thead>
                <tr>
                  <th>Nota</th>
                  <th>Descrição</th>
                  <th className={estilos.numero}>Quantidade</th>
                  <th>De</th>
                  <th>Para</th>
                </tr>
              </thead>
              <tbody>
                {previa.amostra.map((item) => (
                  <tr key={item.item_id}>
                    <td>{item.numero_nota ?? item.nota_id}</td>
                    <td className={estilos.descricao}>{item.descricao_original}</td>
                    <td className={estilos.numero}>
                      {item.unidade ?? ""} {formatarDecimal(item.quantidade, 4)}
                    </td>
                    <td>
                      {item.de.situacao === "fora"
                        ? "Fora da conta"
                        : `${formatarDecimal(item.de.quantidade)} ${item.de.unidade_final ?? ""}`}
                    </td>
                    <td title={item.para.fator_descricao ?? undefined}>
                      {item.para.situacao === "fora"
                        ? "Fora da conta"
                        : `${formatarDecimal(item.para.quantidade)} ${item.para.unidade_final ?? ""}`}
                      {item.para.fator_descricao && <div className={estilos.nota}>{item.para.fator_descricao}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
