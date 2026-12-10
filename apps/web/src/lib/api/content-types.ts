import type { components } from "./schema";

type Schemas = components["schemas"];
export type ProjectOut = Schemas["ProjectOut"];
export type ProjectDetail = Schemas["ProjectDetail"];
export type ProjectClaimOut = Schemas["ProjectClaimOut"];
export type PlanOut = Schemas["PlanOut"];
export type ContentOut = Schemas["ContentOut"];
export type ContentSummary = Schemas["ContentSummary"];
export type VerificationPage = Schemas["VerificationPage"];
export type VerificationRunOut = Schemas["VerificationRunOut"];
export type VerifiedClaimOut = Schemas["VerifiedClaimOut"];
export type EvidenceOut = Schemas["EvidenceOut"];
export type CorrectionPage = Schemas["CorrectionPage"];
export type CorrectionOut = Schemas["CorrectionOut"];
export type ProposalOut = Schemas["ProposalOut"];
export type ConsistencyReport = Schemas["ConsistencyReport"];
export type ConsistencyGroup = Schemas["ConsistencyGroup"];
