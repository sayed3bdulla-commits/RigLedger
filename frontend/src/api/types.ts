// Mirrors backend/app/schemas/auth.py
export type Role = "admin" | "partner_manager" | "editor" | "viewer";
export type Permission = "view" | "edit_operations" | "manage_partners" | "admin";

export interface User {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  is_owner?: boolean;
  partner_id: number | null;
  last_login_at: string | null;
  created_at: string;
}

export interface Me {
  user: User;
  permissions: Permission[];
  csrf_token: string;
  session_expires_at: string;
}
