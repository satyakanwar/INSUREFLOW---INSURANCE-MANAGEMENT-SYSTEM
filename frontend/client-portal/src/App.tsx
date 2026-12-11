import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";

import { AssistantWidget } from "./components/assistant/AssistantWidget";
import { Shell } from "./components/layout/Shell";
import { Loading } from "./components/ui/ui";
import { useAuth } from "./lib/auth";
import { AiAssistantPage } from "./pages/ai-assistant";
import { ApplicationDetailPage, ApplicationsPage, ApplyPage } from "./pages/applications";
import { AssistantPage } from "./pages/assistant";
import { ForgotPasswordPage, LoginPage, RegisterPage, ResetPasswordPage, VerifyEmailPage } from "./pages/auth";
import { ClaimDetailPage, ClaimsPage, NewClaimPage } from "./pages/claims";
import { DashboardPage } from "./pages/dashboard";
import { NotificationsPage } from "./pages/notifications";
import { PayPage, PaymentsPage } from "./pages/payments";
import { CalculatorPage, ComparePage, PlanDetailPage, PlansPage, QuotesPage } from "./pages/plans";
import { PoliciesPage, PolicyDetailPage } from "./pages/policies";
import { ProfilePage } from "./pages/profile";

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <Loading text="Restoring your session..." />;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return <>{children}</>;
}

function PublicOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <Loading />;
  return status === "authenticated" ? <Navigate to="/" replace /> : <>{children}</>;
}

function NotFound() {
  return <div className="py-20 text-center"><h1 className="text-2xl font-semibold">Page not found</h1><a href="/" className="mt-4 inline-block text-brand-700">Go to dashboard</a></div>;
}

export default function App() {
  return (
    <>
    <Routes>
      <Route path="/login" element={<PublicOnly><LoginPage /></PublicOnly>} />
      <Route path="/register" element={<PublicOnly><RegisterPage /></PublicOnly>} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/verify-email" element={<VerifyEmailPage />} />
      <Route element={<RequireAuth><Shell /></RequireAuth>}>
        <Route index element={<DashboardPage />} />
        <Route path="plans" element={<PlansPage />} />
        <Route path="plans/compare" element={<ComparePage />} />
        <Route path="plans/:id" element={<PlanDetailPage />} />
        <Route path="calculator" element={<CalculatorPage />} />
        <Route path="quotes" element={<QuotesPage />} />
        <Route path="apply/:quoteId" element={<ApplyPage />} />
        <Route path="applications" element={<ApplicationsPage />} />
        <Route path="applications/:id" element={<ApplicationDetailPage />} />
        <Route path="pay/:purpose/:referenceId" element={<PayPage />} />
        <Route path="policies" element={<PoliciesPage />} />
        <Route path="policies/:id" element={<PolicyDetailPage />} />
        <Route path="payments" element={<PaymentsPage />} />
        <Route path="claims" element={<ClaimsPage />} />
        <Route path="claims/new" element={<NewClaimPage />} />
        <Route path="claims/:id" element={<ClaimDetailPage />} />
        <Route path="ai-assistant" element={<AiAssistantPage />} />
        <Route path="assistant" element={<AssistantPage />} />
        <Route path="notifications" element={<NotificationsPage />} />
        <Route path="profile" element={<ProfilePage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
    <AssistantWidget />
    </>
  );
}
