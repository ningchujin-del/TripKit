export interface TrendRow {date:string;real_runs:number;saved_guides:number;new_users:number;active_users:number}
export interface City {name:string;longitude:number|null;latitude:number|null;province:string|null;country:string|null;count:number;share_pct:number|null}
export interface NodeState {name:string;total:number;succeeded:number;failed:number;running:number;pending:number;unknown:number;last_status:string;last_seen:string|null;average_duration_ms:number|null;timed_samples:number}
export interface DashboardStats {
  meta:{public_view?:boolean;generated_at:string;timezone:string;days:number;from:string;to:string;scope:{all_regions:boolean;region:string|null;label:string};unknown_guide_creation_dates:number;definitions:Record<string,string>}
  core:{users_total:number;guides_total:number;published_guides:number;today_new_guides:number;today_new_users:number;success_rate_pct:number|null}
  trends:TrendRow[]
  users:{active_accounts:number;disabled_accounts:number;active_in_period:number;registered_in_period:number;role_distribution:{code:string;name:string;count:number}[]}
  destinations:{cities:City[];city_count:number;available_cities:number;provinces:{name:string;count:number}[];mapped_guides:number;unmapped_guides:number;domestic_guides:number;international_guides:number}
  budget:{currency:string;average_per_person:number|null;valid_samples:number;missing_budget:number;distribution:{key:string;label:string;lower:number;upper:number|null;count:number;share_pct:number|null}[];cost_breakdown:{key:string;label:string;amount:number;share_pct:number|null}[];total_estimated_cost:number;cost_samples:number;missing_cost:number}
  agents:{total:number;pending:number;running:number;succeeded:number;failed:number;unknown:number;success_rate_pct:number|null;failure_rate_pct:number|null;average_duration_ms:number|null;timed_samples:number;nodes:NodeState[]}
}
