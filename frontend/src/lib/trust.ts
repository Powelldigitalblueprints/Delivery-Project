/**
 * Trust-page + mode helpers (P1 PR-D). Pure and unit-tested.
 *
 * Support contact details come ONLY from build-time config
 * (VITE_SUPPORT_PHONE / VITE_SUPPORT_WHATSAPP / VITE_SUPPORT_EMAIL).
 * Nothing is invented here: when none is configured the Support page
 * says so honestly. There is no in-app support messaging in the
 * product today, so we never promise one.
 */

export interface SupportContact {
  phone: string | null;
  whatsapp: string | null;
  email: string | null;
  /** True when at least one real contact channel is configured. */
  configured: boolean;
}

const clean = (v: string | undefined): string | null => {
  const t = (v ?? "").trim();
  return t.length > 0 ? t : null;
};

export function supportContact(env: {
  VITE_SUPPORT_PHONE?: string;
  VITE_SUPPORT_WHATSAPP?: string;
  VITE_SUPPORT_EMAIL?: string;
}): SupportContact {
  const phone = clean(env.VITE_SUPPORT_PHONE);
  const whatsapp = clean(env.VITE_SUPPORT_WHATSAPP);
  const email = clean(env.VITE_SUPPORT_EMAIL);
  return { phone, whatsapp, email, configured: Boolean(phone || whatsapp || email) };
}

/** tel: href — keep a leading + and digits only. */
export const telHref = (phone: string): string =>
  `tel:${phone.trim().startsWith("+") ? "+" : ""}${phone.replace(/\D/g, "")}`;

/** wa.me needs international digits only (no +, spaces or leading 0 handling:
 *  the configured value is expected in international format). */
export const whatsappHref = (whatsapp: string): string =>
  `https://wa.me/${whatsapp.replace(/\D/g, "")}`;

/**
 * Mock mode is FAIL-CLOSED: sample data only when explicitly opted in
 * (`VITE_USE_MOCKS=true`) AND running the dev server. A production build
 * (`import.meta.env.DEV === false`) is always live, even if the env var
 * is missing or accidentally set to "true" in the hosting dashboard.
 * `api/index.ts` inlines this exact expression so Vite can dead-code
 * eliminate the mock module from production bundles.
 */
export function shouldUseMocks(value: string | undefined, isDev: boolean): boolean {
  return isDev && value === "true";
}

const TITLES: Array<[RegExp, string]> = [
  [/^\/$/, "YENKOPA — Let's Get Moving."],
  [/^\/book\/?$/, "Book a delivery — YENKOPA"],
  [/^\/auth\/?$/, "Sign in — YENKOPA"],
  [/^\/orders\/?$/, "My orders — YENKOPA"],
  [/^\/orders\/[^/]+\/track\/?$/, "Track your delivery — YENKOPA"],
  [/^\/t\/[^/]+\/?$/, "Track your delivery — YENKOPA"],
  [/^\/merchant\/?$/, "Business workspace — YENKOPA"],
  [/^\/rider\/?$/, "Rider workspace — YENKOPA"],
  [/^\/admin\/?$/, "Admin — YENKOPA"],
  [/^\/support\/?$/, "Support — YENKOPA"],
  [/^\/terms\/?$/, "Terms of service — YENKOPA"],
  [/^\/privacy\/?$/, "Privacy policy — YENKOPA"],
  [/^\/refunds?\/?$/, "Refunds & cover — YENKOPA"],
];

export function pageTitleForPath(pathname: string): string {
  for (const [re, title] of TITLES) if (re.test(pathname)) return title;
  return "Page not found — YENKOPA";
}

export const TRUST_LINKS = [
  { to: "/support", label: "Support" },
  { to: "/terms", label: "Terms" },
  { to: "/privacy", label: "Privacy" },
  { to: "/refund", label: "Refunds & cover" },
] as const;
