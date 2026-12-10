import { Navigate, Outlet, useParams } from "react-router-dom";
import { useAuth } from "./ContextoAuth";
import { ehAdministrador } from "./papeis";

/**
 * Gate adicional sobre RotaProtegida (que já garante usuário logado): só
 * administrador ou superadministrador passa. Usado só na rota de Aprovação de
 * Cadastros -- o item nem aparece na sidebar para não-admins (LayoutApp),
 * mas a rota também precisa se proteger para quem digitar a URL direto.
 */
export function RotaAdmin() {
  const { usuario } = useAuth();
  const { casoId } = useParams<{ casoId: string }>();

  if (!ehAdministrador(usuario?.role)) {
    return <Navigate to={casoId ? `/casos/${casoId}/dashboard` : "/"} replace />;
  }
  return <Outlet />;
}
