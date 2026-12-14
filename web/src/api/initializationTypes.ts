export interface InitPolicy { fixed_assets_treatment: 'capitalize' | 'expense'; capitalize_min: string; crypto_measurement: 'fair_value' | 'cost' }
export interface InitAccount { draft_id: string; channel: string; label: string; params: Record<string, string>; funding_ref?: string | null; opened_on?: string | null }
export interface InitDraft { functional_currency?: string; managed_accounts?: import('./accountRegistration').ManagedAccountDraft[]; ledger_name: string; start_month: string; accounts: InitAccount[]; policy: InitPolicy; opening_balances: { draft_id: string; target_key: string; currency: string; amount: string }[] }
export interface InitAction { kind: 'resume_setup' | 'month' | 'settings' | 'recover'; month?: string }
export interface InitPolicyOverview {
 editable: { field: keyof InitPolicy; label: string; options?: { value: string; label: string }[] }[];
 carried_settings: { key: string; label: string; display_value: string }[];
 other_capitalize_min: { currency: string; amount: string }[];
}
export interface Initialization {
 policy_overview?: InitPolicyOverview;
 starter_rules?: { category: string; names: string[] }[];
 mode: 'own' | 'demo' | 'legacy'; status: 'not_started' | 'draft' | 'ready' | 'recovery_required'; required: boolean; revision: string; draft: InitDraft | null; defaults: InitDraft;
 limits: { institutions?: import('./accountRegistration').ManagedInstitution[]; managed_products?: ('deposit' | 'credit_card')[]; accounts_editable: boolean; functional_currency: string; functional_currency_editable?: boolean; capitalize_min?: Record<string, string>; currencies: string[]; supported_policy_keys: string[]; policy_options: { fixed_assets_treatment: string[]; crypto_measurement: string[] }; amount_integer_digits: number; amount_fraction_digits: number };
 account_options: { draft_id: string; label: string; funding_required: boolean; funding_targets: { ref: string; label: string; scope: 'draft' | 'existing'; channel: string }[]; balance_targets: { key: string; label: string; currencies: string[] }[] }[];
 issues: { field: string; code: string; detail: string }[]; allowed_actions: ('save' | 'confirm' | 'recover')[];
 execution: { id: string; state: string } | null; next_action: InitAction | null;
}
export interface InitCommitted { created?: boolean; initialization: Initialization; workspace: { id: string; name: string }; next_action: InitAction | null }
