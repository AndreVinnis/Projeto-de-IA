/**
 * Formata uma string decimal ("1234.5000") no padrão pt-BR ("1.234,5") com
 * até `casas` casas, sem passar por number (não perde precisão). Arredonda
 * meio para cima em valor absoluto. Texto que não seja decimal volta como veio.
 */
export function formatarDecimal(valor: string | null | undefined, casas = 3): string {
  if (valor === null || valor === undefined || valor === "") return "-";
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(valor.trim());
  if (!m) return valor;
  const negativo = m[1] === "-";
  let inteira = m[2];
  let fracao = m[3] ?? "";

  if (fracao.length > casas) {
    const arredondaPraCima = fracao.charCodeAt(casas) >= 53; // '5'
    fracao = fracao.slice(0, casas);
    if (arredondaPraCima) {
      const soDigitos = inteira + fracao;
      const somado = (BigInt(soDigitos) + 1n).toString().padStart(soDigitos.length, "0");
      inteira = somado.slice(0, somado.length - fracao.length);
      fracao = somado.slice(somado.length - fracao.length);
    }
  }
  fracao = fracao.replace(/0+$/, "");
  inteira = inteira.replace(/^0+(?=\d)/, "");
  const agrupada = inteira.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const ehZero = /^0*$/.test(inteira) && fracao === "";
  return `${negativo && !ehZero ? "-" : ""}${agrupada}${fracao ? `,${fracao}` : ""}`;
}
