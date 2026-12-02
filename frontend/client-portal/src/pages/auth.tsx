import { zodResolver } from "@hookform/resolvers/zod";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { z } from "zod";

import { Brand } from "../components/layout/Shell";
import { FormError, Input } from "../components/ui/form";
import { Alert, Button } from "../components/ui/ui";
import { api, errorMessage } from "../lib/api";
import { useAuth } from "../lib/auth";

const password = z.string().min(10, "At least 10 characters").max(128).regex(/[A-Za-z]/, "Include a letter").regex(/\d/, "Include a digit");

export function AuthLayout({ title, subtitle, children }: { title: string; subtitle?: ReactNode; children: ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="hidden flex-col justify-between bg-brand-800 p-12 text-brand-50 lg:flex">
        <Brand />
        <div>
          <p className="text-3xl font-semibold leading-tight text-white">Health cover for the people who matter, managed in one place.</p>
          <p className="mt-4 max-w-md text-brand-100">Compare plans, get an instant quote, buy and renew policies, and track claims from hospital bill to settlement.</p>
        </div>
        <p className="text-xs text-brand-200">Development system · synthetic data only</p>
      </div>
      <div className="flex items-center justify-center p-6">
        <div className="w-full max-w-md">
          <div className="mb-8 lg:hidden"><Brand /></div>
          <h1 className="text-2xl font-semibold">{title}</h1>
          {subtitle && <p className="mt-1 text-sm text-slate-600">{subtitle}</p>}
          <div className="mt-6">{children}</div>
        </div>
      </div>
    </div>
  );
}

const loginSchema = z.object({ email: z.string().email("Enter a valid email"), password: z.string().min(1, "Enter your password") });

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation() as { state?: { from?: string } };
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState } = useForm<z.infer<typeof loginSchema>>({ resolver: zodResolver(loginSchema) });
  const onSubmit = handleSubmit(async (v) => {
    setError(null);
    try {
      await login(v.email, v.password);
      navigate(location.state?.from ?? "/", { replace: true });
    } catch (e) {
      setError(errorMessage(e));
    }
  });
  return (
    <AuthLayout title="Sign in" subtitle={<>New to InsureFlow? <Link className="font-medium text-brand-700" to="/register">Create an account</Link></>}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <FormError message={error} />
        <Input label="Email" type="email" autoComplete="email" {...register("email")} error={formState.errors.email?.message} />
        <Input label="Password" type="password" autoComplete="current-password" {...register("password")} error={formState.errors.password?.message} />
        <div className="flex justify-end text-sm"><Link to="/forgot-password" className="text-brand-700">Forgot password?</Link></div>
        <Button type="submit" className="w-full" loading={formState.isSubmitting}>Sign in</Button>
      </form>
    </AuthLayout>
  );
}

const registerSchema = z.object({
  fullName: z.string().min(2, "Enter your full name").max(150),
  email: z.string().email("Enter a valid email"),
  phone: z.string().regex(/^\+?[0-9]{10,15}$/, "10-15 digits, optionally starting with +").or(z.literal("")),
  password,
  confirm: z.string(),
  terms: z.literal(true, { error: "Please accept the terms" }),
}).refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match" });

export function RegisterPage() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState } = useForm<z.infer<typeof registerSchema>>({ resolver: zodResolver(registerSchema) });
  const onSubmit = handleSubmit(async (v) => {
    setError(null);
    try {
      await api.post("/auth/register", { fullName: v.fullName, email: v.email, phone: v.phone || null, password: v.password });
      navigate("/login", { state: { registered: true } });
    } catch (e) {
      setError(errorMessage(e));
    }
  });
  return (
    <AuthLayout title="Create your account" subtitle={<>Already registered? <Link className="font-medium text-brand-700" to="/login">Sign in</Link></>}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <FormError message={error} />
        <Input label="Full name" autoComplete="name" required {...register("fullName")} error={formState.errors.fullName?.message} />
        <Input label="Email" type="email" autoComplete="email" required {...register("email")} error={formState.errors.email?.message} />
        <Input label="Mobile number" type="tel" autoComplete="tel" placeholder="+919812345678" {...register("phone")} error={formState.errors.phone?.message} />
        <Input label="Password" type="password" autoComplete="new-password" required hint="At least 10 characters with letters and digits" {...register("password")} error={formState.errors.password?.message} />
        <Input label="Confirm password" type="password" autoComplete="new-password" required {...register("confirm")} error={formState.errors.confirm?.message} />
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input type="checkbox" className="mt-0.5 h-4 w-4 rounded border-slate-300" {...register("terms")} />
          <span>I agree to the terms of use and privacy notice. I understand this is a development system using synthetic data.</span>
        </label>
        {formState.errors.terms && <p className="text-xs text-red-600">{formState.errors.terms.message}</p>}
        <Button type="submit" className="w-full" loading={formState.isSubmitting}>Create account</Button>
      </form>
    </AuthLayout>
  );
}

export function ForgotPasswordPage() {
  const [sent, setSent] = useState(false);
  const { register, handleSubmit, formState } = useForm<{ email: string }>({ resolver: zodResolver(z.object({ email: z.string().email("Enter a valid email") })) });
  const onSubmit = handleSubmit(async (v) => { await api.post("/auth/password/forgot", v).catch(() => undefined); setSent(true); });
  return (
    <AuthLayout title="Reset your password" subtitle={<Link className="text-brand-700" to="/login">Back to sign in</Link>}>
      {sent ? (
        <Alert tone="green">If an account exists for that email, we have sent a reset link. In local development the email is saved under <code>var/mail</code>.</Alert>
      ) : (
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          <Input label="Email" type="email" {...register("email")} error={formState.errors.email?.message} />
          <Button type="submit" className="w-full" loading={formState.isSubmitting}>Send reset link</Button>
        </form>
      )}
    </AuthLayout>
  );
}

const resetSchema = z.object({ password, confirm: z.string() }).refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match" });

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState } = useForm<z.infer<typeof resetSchema>>({ resolver: zodResolver(resetSchema) });
  const token = params.get("token") ?? "";
  const onSubmit = handleSubmit(async (v) => {
    try {
      await api.post("/auth/password/reset", { token, newPassword: v.password });
      navigate("/login");
    } catch (e) {
      setError(errorMessage(e));
    }
  });
  return (
    <AuthLayout title="Choose a new password">
      {!token ? <Alert tone="red">This reset link is incomplete. Request a new one.</Alert> : (
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          <FormError message={error} />
          <Input label="New password" type="password" autoComplete="new-password" {...register("password")} error={formState.errors.password?.message} />
          <Input label="Confirm password" type="password" autoComplete="new-password" {...register("confirm")} error={formState.errors.confirm?.message} />
          <Button type="submit" className="w-full" loading={formState.isSubmitting}>Update password</Button>
        </form>
      )}
    </AuthLayout>
  );
}

export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const [state, setState] = useState<"idle" | "ok" | "error">("idle");
  const [message, setMessage] = useState("");
  const verify = async () => {
    try {
      const { data } = await api.post<{ message: string }>("/auth/verify-email", { token: params.get("token") });
      setMessage(data.message);
      setState("ok");
    } catch (e) {
      setMessage(errorMessage(e));
      setState("error");
    }
  };
  return (
    <AuthLayout title="Verify your email">
      {state === "idle" && <Button onClick={verify}>Confirm my email address</Button>}
      {state === "ok" && <Alert tone="green">{message} <Link to="/login" className="font-medium underline">Sign in</Link></Alert>}
      {state === "error" && <Alert tone="red">{message}</Alert>}
    </AuthLayout>
  );
}
