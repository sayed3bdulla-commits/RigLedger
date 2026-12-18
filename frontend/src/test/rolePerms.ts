import type { Permission, Role } from "../api/types";

// Mirrors ROLE_PERMISSIONS in backend/app/core/security.py (the backend is authoritative).
export const ROLE_PERMS: Record<Role, Permission[]> = {
  viewer: ["view"],
  editor: ["edit_operations", "view"],
  partner_manager: ["manage_partners", "view"],
  admin: ["admin", "edit_operations", "manage_partners", "view"],
};
