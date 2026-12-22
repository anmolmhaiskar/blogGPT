/** Shapes of /api/blogs (see backend/app/schemas/blog.py). */

export type BlogStatus =
  | 'researching'
  | 'awaiting_approval'
  | 'writing'
  | 'awaiting_review'
  | 'evaluating'
  | 'done'
  | 'failed';

export type Length = 'short' | 'medium' | 'long';
export type BlogFormat = 'explainer' | 'how_to' | 'listicle' | 'comparison' | 'opinion';
export type Creativity = 'precise' | 'balanced' | 'creative';
export type Depth = 'brief' | 'standard' | 'deep';
export type ReviewAction = 'approve' | 'edit' | 'reject';

export interface BlogOptions {
  tone: string;
  audience: string;
  length: Length;
  format: BlogFormat;
  keywords: string[];
  creativity: Creativity;
  images: boolean;
  diagrams: boolean;
  citations: boolean;
  evaluate: boolean;
}

export interface OutlineSection {
  heading: string;
  key_points: string[];
  source_ids: number[];
  depth: Depth;
  image_prompt: string | null;
  diagram_idea: string | null;
}

export interface Outline {
  title: string;
  sections: OutlineSection[];
}

export interface Source {
  id: number;
  title: string;
  url: string;
  snippet: string;
}

export interface BlogImage {
  section_index: number;
  url: string;
  alt_text: string;
}

export interface Blog {
  id: string;
  topic: string;
  title: string;
  status: BlogStatus;
  /** Progress while busy, e.g. "writing_sections:2/5". */
  stage: string | null;
  options: BlogOptions;
  outline: Outline | null;
  sources: Source[];
  content_md: string;
  images: BlogImage[];
  revision_count: number;
  edits_left: number;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface BlogSummary {
  id: string;
  topic: string;
  title: string;
  status: BlogStatus;
  updated_at: string;
}

/** Statuses with a background job running: poll while in one of these. */
export const BUSY_STATUSES: readonly BlogStatus[] = ['researching', 'writing'];

export const MAX_SECTIONS = 12;
