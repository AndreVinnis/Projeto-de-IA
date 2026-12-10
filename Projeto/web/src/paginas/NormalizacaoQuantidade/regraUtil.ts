import type {
  AssinaturaGrupo,
  CamposRegra,
  ContadorModo,
  EscopoRegra,
  GrupoQuantidade,
  OrigemPeso,
  RegraConversao,
  UnidadeAlvo,
} from "../../api/quantidade";
import { UNIDADES_ALVO } from "../../api/quantidade";

export const ROTULO_ESCOPO: Record<EscopoRegra, string> = {
  item: "Só este item",
  produto_unidade: "Produto + unidade comercial",
  caso_unidade: "Caso + unidade comercial",
};

export const ROTULO_CONTADOR_MODO: Record<ContadorModo, string> = {
  qualquer: "Qualquer contador (FD, FD6, FD10...)",
  sem: "Só unidade sem número (FD ou FD1)",
  exato: "Só um número exato (ex.: FD10)",
};

export const ROTULO_ORIGEM_PESO: Record<OrigemPeso, string> = {
  nenhum: "Sem peso (não usa quilos)",
  descricao: "Peso lido da descrição",
  fixo: "Peso fixo informado",
};

export const ROTULO_UNIDADE_ALVO: Record<UnidadeAlvo, string> = {
  KG: "KG (quilos)",
  PCT: "PCT (pacotes)",
  UN: "UN (unidades)",
  CX: "CX (caixas)",
};

export const ROTULO_CONFIANCA: Record<string, string> = { media: "média", baixa: "baixa" };

const UNIDADES_QUILO = new Set([
  "KG", "KGS", "KGM", "KGR", "K", "KILO", "KILOS", "QUILO", "QUILOS", "QUILOGRAMA", "QUILOGRAMAS",
]);

export function ehFamiliaQuilo(familia: string | null | undefined): boolean {
  return !!familia && UNIDADES_QUILO.has(familia.trim().toUpperCase());
}

export function unidadeValida(valor: string | null | undefined): valor is UnidadeAlvo {
  return !!valor && (UNIDADES_ALVO as string[]).includes(valor);
}

// Comparação exata entre decimais em string (6 casas, como o backend grava), sem number.
function escalar(valor: string | null | undefined): bigint | null {
  if (valor === null || valor === undefined) return null;
  const m = /^(-?)(\d+)(?:\.(\d*))?$/.exec(valor.trim());
  if (!m) return null;
  const fracao = (m[3] ?? "").padEnd(6, "0").slice(0, 6);
  const inteiro = BigInt(m[2] + fracao);
  return m[1] === "-" ? -inteiro : inteiro;
}

/** contador x peso == fator, exato em 6 casas. */
function contadorVezesPesoIgual(contador: number, peso: string | null, fator: string | null): boolean {
  const p = escalar(peso);
  const f = escalar(fator);
  return p !== null && f !== null && p * BigInt(contador) === f;
}

function decimaisIguais(a: string | null, b: string | null): boolean {
  const x = escalar(a);
  return x !== null && x === escalar(b);
}

/** Campos vazios de uma regra do escopo dado, a partir da assinatura de um grupo. */
export function regraDaAssinatura(
  assinatura: AssinaturaGrupo,
  escopo: EscopoRegra,
  unidadeAlvo: UnidadeAlvo
): CamposRegra {
  const contador = assinatura.contador && assinatura.contador > 0 ? assinatura.contador : null;
  return {
    escopo,
    item_nota_id: null,
    produto_canonico_id: escopo === "produto_unidade" ? assinatura.produto_canonico_id : null,
    familia_unidade: escopo === "item" ? null : assinatura.familia_unidade,
    contador: escopo === "item" ? null : contador,
    contador_modo: escopo === "item" ? "qualquer" : contador ? "exato" : "sem",
    origem_peso: "nenhum",
    peso_kg_fixo: null,
    unidades_por_embalagem: null,
    usar_contador: false,
    unidade_alvo: unidadeAlvo,
    observacao: null,
  };
}

/**
 * Pré-preenche a regra que reproduz a sugestão do grupo (fator e unidade). É
 * só ponto de partida: a prévia mostra o efeito real e o usuário ajusta.
 */
export function regraDaSugestao(grupo: GrupoQuantidade, escopo: EscopoRegra): CamposRegra {
  const sugestao = grupo.sugestao;
  const alvo: UnidadeAlvo = unidadeValida(sugestao?.unidade) ? sugestao.unidade : unidadeValida(grupo.unidade_contagem) ? grupo.unidade_contagem : "KG";
  const regra = regraDaAssinatura(grupo.assinatura, escopo, alvo);
  const fator = sugestao?.fator ?? null;
  const { contador, peso_lido_kg: peso, familia_unidade: familia } = grupo.assinatura;
  const colado = contador && contador > 0 ? contador : null;
  // Com escopo item o contador não vai na regra, mas "usar contador" ainda vale (FD10 -> 10).
  if (fator === null) {
    if (alvo === "KG" && !ehFamiliaQuilo(familia)) regra.origem_peso = peso ? "descricao" : "fixo";
    return regra;
  }
  if (alvo === "KG") {
    if (ehFamiliaQuilo(familia)) return regra;
    if (peso && decimaisIguais(peso, fator)) {
      regra.origem_peso = "descricao";
    } else if (peso && colado && contadorVezesPesoIgual(colado, peso, fator)) {
      regra.origem_peso = "descricao";
      regra.usar_contador = true;
    } else {
      regra.origem_peso = "fixo";
      regra.peso_kg_fixo = fator;
    }
  } else if (ehFamiliaQuilo(familia)) {
    regra.origem_peso = peso ? "descricao" : "fixo";
  } else if (colado && decimaisIguais(String(colado), fator)) {
    regra.usar_contador = true;
  } else if (!decimaisIguais("1", fator)) {
    regra.unidades_por_embalagem = fator;
  }
  return regra;
}

/** Regra existente -> campos do formulário (para Alterar). */
export function camposDaRegra(regra: RegraConversao): CamposRegra {
  return {
    escopo: regra.escopo,
    item_nota_id: regra.item_nota_id,
    produto_canonico_id: regra.produto_canonico_id,
    familia_unidade: regra.familia_unidade,
    contador: regra.contador,
    contador_modo: regra.contador_modo,
    origem_peso: regra.origem_peso,
    peso_kg_fixo: regra.peso_kg_fixo,
    unidades_por_embalagem: regra.unidades_por_embalagem,
    usar_contador: regra.usar_contador,
    unidade_alvo: regra.unidade_alvo,
    observacao: regra.observacao,
  };
}

/** Resumo legível de uma regra: "FD com contador exato 10: 10 un/emb. x peso da descrição -> KG". */
export function descreverRegra(regra: CamposRegra): string {
  const partes: string[] = [];
  if (regra.familia_unidade) {
    const contador =
      regra.contador_modo === "exato" ? ` com contador ${regra.contador}` : regra.contador_modo === "sem" ? " sem contador" : "";
    partes.push(`${regra.familia_unidade}${contador}`);
  }
  const fatores: string[] = [];
  if (regra.usar_contador) fatores.push("contador da unidade");
  else if (regra.unidades_por_embalagem) fatores.push(`${regra.unidades_por_embalagem.replace(".", ",")} por embalagem`);
  if (regra.origem_peso === "descricao") fatores.push("peso da descrição");
  if (regra.origem_peso === "fixo") fatores.push(`${(regra.peso_kg_fixo ?? "").replace(".", ",")} kg`);
  const conta = fatores.length > 0 ? fatores.join(" x ") : "1 por unidade comercial";
  return `${partes.length > 0 ? `${partes.join(" ")}: ` : ""}${conta} -> ${regra.unidade_alvo}`;
}
