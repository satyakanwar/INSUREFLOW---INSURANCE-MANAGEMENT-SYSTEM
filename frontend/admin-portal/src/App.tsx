import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";

import { Shell } from "./components/layout/Shell";
import { Loading } from "./components/ui/ui";
import { useAuth } from "./lib/auth";
import { can } from "./lib/permissions";
import { AiClaimsPage } from "./pages/ai-claims";
import { AccountPage, AuditPage, DocumentsPage, ReportsPage, UsersPage } from "./pages/admin";
import { ForgotPasswordPage, LoginPage, ResetPasswordPage } from "./pages/auth";
import { CustomerDetailPage, CustomersPage } from "./pages/customers";
import { DashboardPage } from "./pages/dashboard";
import { KnowledgeAssistantPage } from "./pages/assistant";
import { KnowledgeBasePage } from "./pages/knowledge";
import { PlanDetailPage, PlanFormPage, ProductsPage } from "./pages/products";
import { ApplicationDetailPage, ApplicationsPage, ClaimDetailPage, ClaimsPage, PaymentsPage, PoliciesPage, PolicyDetailPage } from "./pages/work";

function RequireStaff({ children }: { children: ReactNode }) {
  const { status, user, logout } = useAuth();
  const location = useLocation();
  if (status === "loading") return <Loading text="Restoring session..." />;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (user?.userType !== "staff") { void logout(); return <Navigate to="/login" replace />; }
  return <>{children}</>;
}

function Guard({ perm, children }: { perm: string; children: ReactNode }) {
  const { user } = useAuth();
  return can(user?.roles, perm) ? <>{children}</> : <div className="py-20 text-center"><h1 className="text-xl font-semibold">Not available for your role</h1><p className="mt-2 text-slate-600">Ask a super admin if you need access.</p></div>;
}

export default function App() {
  const { status } = useAuth();
  return (
    <Routes>
      <Route path="/login" element={status === "authenticated" ? <Navigate to="/" replace /> : <LoginPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route element={<RequireStaff><Shell /></RequireStaff>}>
        <Route index element={<DashboardPage />} />
        <Route path="customers" element={<Guard perm="customers:read"><CustomersPage /></Guard>} />
        <Route path="customers/:id" element={<Guard perm="customers:read"><CustomerDetailPage /></Guard>} />
        <Route path="products" element={<Guard perm="products:write"><ProductsPage /></Guard>} />
        <Route path="products/new" element={<Guard perm="products:write"><PlanFormPage /></Guard>} />
        <Route path="products/:id" element={<Guard perm="products:write"><PlanDetailPage /></Guard>} />
        <Route path="products/:id/edit" element={<Guard perm="products:write"><PlanFormPage /></Guard>} />
        <Route path="applications" element={<Guard perm="applications:read"><ApplicationsPage /></Guard>} />
        <Route path="applications/:id" element={<Guard perm="applications:read"><ApplicationDetailPage /></Guard>} />
        <Route path="policies" element={<Guard perm="policies:read"><PoliciesPage /></Guard>} />
        <Route path="policies/:id" element={<Guard perm="policies:read"><PolicyDetailPage /></Guard>} />
        <Route path="payments" element={<Guard perm="payments:read"><PaymentsPage /></Guard>} />
        <Route path="claims" element={<Guard perm="claims:read"><ClaimsPage /></Guard>} />
        <Route path="claims/:id" element={<Guard perm="claims:read"><ClaimDetailPage /></Guard>} />
        <Route path="ai-claims" element={<Guard perm="claims:read"><AiClaimsPage /></Guard>} />
        <Route path="documents" element={<Guard perm="documents:read"><DocumentsPage /></Guard>} />
        <Route path="assistant" element={<KnowledgeAssistantPage />} />
        <Route path="knowledge-base" element={<Guard perm="knowledge:manage"><KnowledgeBasePage /></Guard>} />
        <Route path="users" element={<Guard perm="users:read"><UsersPage /></Guard>} />
        <Route path="audit" element={<Guard perm="audit:read"><AuditPage /></Guard>} />
        <Route path="reports" element={<Guard perm="reports:read"><ReportsPage /></Guard>} />
        <Route path="account" element={<AccountPage />} />
        <Route path="*" element={<div className="py-20 text-center text-slate-600">Page not found</div>} />
      </Route>
    </Routes>
  );
}
