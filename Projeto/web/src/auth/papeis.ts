import type { StatusBadge } from "../componentes/Badge";
import type { RoleUsuario } from "../api/tipos";

// Espelho no front das regras de app/core/auth.py. Só decide o que aparece
// na tela: quem barra de verdade é o backend.

export const ROTULO_PAPEL: Record<RoleUsuario, string> = {
  comum: "Comum",
  administrador: "Administrador",
  superadministrador: "Superadministrador",
};

export const BADGE_PAPEL: Record<RoleUsuario, StatusBadge> = {
  comum: "neutro",
  administrador: "info",
  superadministrador: "evento",
};

/** Administrador ou superadministrador (o super tem todos os acessos do admin). */
export function ehAdministrador(role: RoleUsuario | undefined): boolean {
  return role === "administrador" || role === "superadministrador";
}

export function ehSuperadministrador(role: RoleUsuario | undefined): boolean {
  return role === "superadministrador";
}

/** Superadmin bloqueia comum e admin (nunca outro superadmin); admin, só usuário comum. */
export function podeBloquear(ator: RoleUsuario | undefined, alvo: RoleUsuario): boolean {
  if (ator === "superadministrador") return alvo !== "superadministrador";
  if (ator === "administrador") return alvo === "comum";
  return false;
}
