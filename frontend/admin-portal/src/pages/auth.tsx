import { zodResolver } from "@hookform/resolvers/zod";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { z } from "zod";

import { Brand } from "../components/layout/Shell";
import { FormError, Input } from "../components/ui/form";
import { Alert, Button } from "../components/ui/ui";
import { api, errorMessage, toApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

function Layout({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-900 p-6">
      <div className="w-full max-w-md">
        <div className="mb-6 flex justify-center"><Brand /></div>
        <div className="rounded-xl bg-white p-8 shadow-xl">
          <h1 className="text-xl font-semibold">{title}</h1>
          <div className="mt-6">{children}</div>
        </div>
        <p className="mt-6 text-center text-xs text-slate-400">Authorised staff only. All activity is logged.</p>
      </div>
    </div>
  );
}

const schema = z.object({ email: z.string().email("Enter a valid email"), password: z.string().min(1, "Enter your password"), otp: z.string().optional() });

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation() as { state?: { from?: string } };
  const [error, setError] = useState<string | null>(null);
  const [needOtp, setNeedOtp] = useState(false);
  const { register, handleSubmit, formState } = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) });
  const onSubmit = handleSubmit(async (v) => {
    setError(null);
    try {
      await login(v.email, v.password, v.otp);
      navigate(location.state?.from ?? "/", { replace: true });
    } catch (e) {
      const err = toApiError(e);
      if (err.code === "MFA_REQUIRED") setNeedOtp(true);
      setError(err.message);
    }
  });
  return (
    <Layout title="Staff sign in">
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <FormError message={error} />
        <Input label="Work email" type="email" autoComplete="username" {...register("email")} error={formState.errors.email?.message} />
        <Input label="Password" type="password" autoComplete="current-password" {...register("password")} error={formState.errors.password?.message} />
        {needOtp && <Input label="Authentication code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} {...register("otp")} />}
        <div className="text-right text-sm"><Link to="/forgot-password" className="text-brand-700">Forgot password?</Link></div>
        <Button type="submit" className="w-full" loading={formState.isSubmitting}>Sign in</Button>
      </form>
    </Layout>
  );
}

export function ForgotPasswordPage() {
  const [sent, setSent] = useState(false);
  const { register, handleSubmit } = useForm<{ email: string }>();
  return (
    <Layout title="Reset password">
      {sent ? <Alert tone="green">If the account exists, a reset link has been sent.</Alert> : (
        <form className="space-y-4" onSubmit={handleSubmit(async (v) => { await api.post("/auth/password/forgot", v).catch(() => undefined); setSent(true); })}>
          <Input label="Work email" type="email" {...register("email", { required: true })} />
          <Button type="submit" className="w-full">Send reset link</Button>
        </form>
      )}
      <p className="mt-4 text-sm"><Link to="/login" className="text-brand-700">Back to sign in</Link></p>
    </Layout>
  );
}

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState } = useForm<{ password: string }>();
  return (
    <Layout title="Choose a new password">
      <form className="space-y-4" onSubmit={handleSubmit(async (v) => {
        try { await api.post("/auth/password/reset", { token: params.get("token"), newPassword: v.password }); navigate("/login"); } catch (e) { setError(errorMessage(e)); }
      })}>
        <FormError message={error} />
        <Input label="New password" type="password" hint="At least 10 characters with letters and digits" {...register("password", { required: true, minLength: 10 })} />
        <Button type="submit" className="w-full" loading={formState.isSubmitting}>Update password</Button>
      </form>
    </Layout>
  );
}
