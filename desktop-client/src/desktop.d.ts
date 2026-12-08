type TokenUsage = { input_tokens: number; output_tokens: number; total_tokens: number; cache_hit_tokens: number; cache_miss_tokens: number; requests: number; unknown_requests: number; failed_requests: number; complete?: boolean }
type ClarificationRequest = { kind?: 'question'; id: string; questions: { id: string; title: string; options: { id: string; label: string; description?: string }[] }[] }
type VerificationRequest = { kind: 'verification'; id: string; channel: string; purpose: string; destination: string; expires_at_ms: number; server_now_ms: number }
type DepartmentRecord = { id: string | null; name: string; employee_count: number }
type PersonalProfile = { name: string; account: string; avatar: string | null; department: string; job_title: string; phone: string; employment_status: 'active' | 'resigned' }
type EmployeeRecord = { id: string; user_id: string; name: string; account: string; avatar: string | null; department: string; job_title: string; phone: string; employment_status: 'active' | 'resigned'; linked_accounts: {platform: string; account: string}[] }
type DesktopRelease = { version: string; filename: string; size: number; sha256: string; notes: string; published_at: string; download_path: string }
type UpdateStatus = { phase: 'idle' | 'checking' | 'available' | 'downloading' | 'verifying' | 'installing' | 'current' | 'error'; current_version: string; release: DesktopRelease | null; percent: number; downloaded?: number; speed_bytes_per_second?: number; remaining_seconds?: number | null; message: string }
type ThemeMode = 'light' | 'dark'
type LoginPreferences = { remember: boolean; account: string; theme?: ThemeMode }
type CurrentUser = { name?: string; avatar?: string | null; id: string; username: string; role: 'admin' | 'employee'; workspace_id: string; permissions: string[] }
type Session = { user: CurrentUser; expires_at: number; remember: boolean }
type AuthResult = { ok: true; data: Session | null } | { ok: false; message: string }
type ServiceResult<T> = { ok: true; data: T } | { ok: false; message: string; status?: number; code?: string; retryable?: boolean }
type AiProvider = { id: string; name: string; base_url: string; model: string; max_tokens: number | null; enabled: boolean; has_api_key: boolean; created_at: number; updated_at: number }
type AiSettings = { providers: AiProvider[]; default_provider_id: string | null; global_prompt: string }
type ToolEvent = { id: string; call_id: string; name: string; command: string; status: 'success' | 'denied' | 'error' | 'cancelled'; duration_ms: number; result: { conversation_id?: string; sent?: boolean; open_conversation?: boolean; title?: string; partial?: boolean; shops?: unknown[]; ok?: boolean; code?: number; msg?: string; version?: string; category?: string; total?: number; next_page?: number; data?: unknown; path?: string; download_path?: string; media_type?: string; file_id?: string; filename?: string; size?: number; sheets?: { name: string; rows: number }[]; skill?: ActiveSkill; skill_readonly?: boolean; error?: { code: string; message: string } } }
type ChatAttachment = { id: string; filename: string; size: number; media_type: string; path: string }
type MessageSelectedSkill = { id: string; name: string; display_name: string }
type ChatMessage = { provider_name?: string; attached_files?: ChatAttachment[]; selected_skills?: MessageSelectedSkill[]; collaboration_open?: { conversation_id: string; title: string }; usage?: TokenUsage; execution_id?: string; id: string; role: 'user' | 'assistant'; content: string; created_at: number; elapsed_ms?: number; model_elapsed_ms?: number; reasoning_content?: string; interrupted?: boolean; thinking?: boolean; reasoning_effort?: 'low' | 'high' | 'max'; tool_events?: ToolEvent[]; uploaded_file?: UploadInvitation }
type ChatProgress = { interaction?: ClarificationRequest | VerificationRequest | null; status: 'running' | 'awaiting_input'; phase: 'waiting' | 'preparing' | 'summarizing' | 'model' | 'tool' | 'stopping' | 'finishing'; elapsed_ms: number; phase_elapsed_ms: number; model_elapsed_ms: number; model_calls: number; summary_calls: number; tools_completed: number; tool_name: string | null; reasoning_content?: string }
type ExecutionToolProgress = { current?: number; total?: number; page?: number; total_pages?: number; batch?: number; total_batches?: number; rows?: number; unit?: 'rows' | 'pages' | 'batches' | 'items' }
type ExecutionError = { code: string; layer: 'tool' | 'runtime' | 'storage' | 'service'; message: string }
type ExecutionToolStatus = 'queued' | 'running' | 'success' | 'partial' | 'error' | 'denied' | 'cancelled' | 'interrupted'
type ExecutionTool = { id: string; label: string; command: string; status: ExecutionToolStatus; created_at: number; started_at: number | null; finished_at: number | null; elapsed_ms: number; progress: ExecutionToolProgress | null; error: ExecutionError | null; tool_event_id?: string | null }
type ExecutionStatus = 'queued' | 'running' | 'waiting' | 'cancelling' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
type ExecutionCounts = { queued: number; running: number; success: number; partial: number; error: number; denied: number; cancelled: number; interrupted: number }
type ExecutionSummary = { schema_version: number; request_id: string; conversation_id: string; attempt: number; entry_point: string; status: ExecutionStatus; phase: string; created_at: number; updated_at: number; finished_at: number | null; seq: number; error: ExecutionError | null; model_calls: number; tools_completed: number; queue_position: number | null; counts: ExecutionCounts; tool_count: number; current_tools: ExecutionTool[]; latest_tool: ExecutionTool | null; has_tool_errors: boolean; partial_results: boolean; elapsed_ms: number }
type ExecutionListing = { schema_version: number; display: 'usage' | 'execution'; server_now_ms: number; active: ExecutionSummary[]; recent: ExecutionSummary[] }
type ExecutionDetail = ExecutionSummary & { tools: ExecutionTool[]; offset: number; has_more: boolean }
type SkillScope = 'personal' | 'shared'
type SkillActivationSource = 'user' | 'auto'
type SkillUploader = { user_id: string; account: string; name: string }
type SkillFileEntry = { path: string; size: number; sha256: string; media_type: string }
type SkillRecord = {
  activated_as_shortcut?: boolean
  id: string
  name: string
  display_name: string
  description: string
  enabled: boolean
  readonly: true
  scope?: SkillScope
  can_manage?: boolean
  uploaded_by: SkillUploader
  created_at: number
  updated_at: number
  revision: string
  size: number
  filename: string
  status?: string
  files: SkillFileEntry[]
}
type SkillDetail = SkillRecord & { instructions: string }
type SkillListResponse = {
  skills: SkillRecord[]
  personal_skills?: SkillRecord[]
  shared_skills?: SkillRecord[]
  used_bytes: number
  reserved_bytes: number
  quota_bytes: number
  available_bytes: number
  readonly: true
}
type ActiveSkill = {
  id: string
  name: string
  display_name: string
  revision: string
  scope?: SkillScope
  activation_source?: SkillActivationSource
  uploaded_by: SkillUploader
}
type CliManualToolSummary = {
  tool: string
  category: string | null
  category_label: string
  description: string
  manual_url: string
}
type CliManualCatalog = {
  version: string
  mode: 'manual'
  editable: false
  tools: CliManualToolSummary[]
  llms_txt: string
}
type CliManualAction = {
  action: string
  description: string
  risk?: string
}
type CliManualDetail = {
  version: string
  tool: string
  category: string | null
  category_label: string
  summary: string
  command: string
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  examples: string[]
  actions?: CliManualAction[]
  markdown: string
}
type Conversation = { id: string; title: string; user_id: string; workspace_id: string; created_at: number; updated_at: number; model: string; provider_name: string; messages: ChatMessage[]; active_skills?: ActiveSkill[]; skill_readonly?: boolean }
type ConversationSummary = Pick<Conversation, 'id' | 'title' | 'created_at' | 'updated_at' | 'model'>
type UploadInvitation = { upload_request_id: string; purpose: string; accepted_extensions: string[]; max_size_bytes: number; expires_at: number; retention_hours: number; status: 'pending' | 'receiving' | 'ready' | 'expired' | 'deleted'; conversation_id?: string; filename?: string; size?: number; file_id?: string; path?: string; sha256?: string }
type UploadProgress = { upload_request_id: string; filename?: string; sent: number; total: number; percent: number }
type MessageKind = 'notice' | 'private'
type NotificationTarget = { conversationId?: string | null; destination?: 'ai' | 'notice' | 'private' | 'request' }
type MessageBox = 'inbox' | 'sent'
type MessagePerson = { user_id: string; name: string; account: string; avatar: string | null; department: string }
type MessageTargetUser = { user_id: string; employee_id: string | null; account: string; name: string; avatar: string | null; department: string }
type MessageDepartment = { id: string; name: string; employee_count: number }
type MessageCountsSummary = {
  notice: { enabled: boolean; unread: number; latest?: { id: string; revision: number; updated_at_ms: number } | null }
  private: { enabled: boolean; unread: number; latest?: { id: string; revision: number; updated_at_ms: number } | null }
  server_now_ms: number
}
type NoticeAudience =
  | { mode: 'all'; department_ids?: string[]; user_ids?: string[] }
  | { mode: 'departments'; department_ids: string[]; user_ids?: string[] }
  | { mode: 'users'; user_ids: string[]; department_ids?: string[] }
type MessageSummary = {
  id: string
  kind: MessageKind
  title: string
  revision: number
  created_at_ms: number
  updated_at_ms: number
  preview: string
  sender: MessagePerson
  recipient?: MessagePerson
  read: boolean | null
  read_at_ms: number | null
  is_recipient: boolean
  can_edit: boolean
  can_delete: boolean
}
type MessageDetail = Omit<MessageSummary, 'preview'> & {
  content: string
  content_format: 'plain_text'
  audience?: NoticeAudience
}
type MessageListResponse = { messages: MessageSummary[]; total: number; page: number; page_size: number }
type MessageTargetsResponse = { users: MessageTargetUser[]; total: number; page: number; page_size: number }
type MessageCreateResult = {
  id: string
  kind: MessageKind
  revision: number
  created_at_ms: number
  recipient_count: number
  request_reused: boolean
  deleted: boolean
}
type MessageReadResult = { id: string; revision: number; read: true; read_at_ms: number }
type NoticeUpdateResult = { id: string; revision: number; updated_at_ms: number }
type NoticeDeleteResult = { id: string; deleted: true }
type SpeechStatus = {
  id: string
  phase: 'preparing' | 'listening' | 'error'
  progress?: number
  text?: string
  message?: string
}
type SpeechStartResult = { ok: true } | { ok: false; message: string }
type SpeechStopResult = { ok: true; text: string } | { ok: false; message: string }
type MeituanLoginMethod = 'password' | 'sms'
type MeituanSession = {
  present: boolean
  expired: boolean
  updated_at?: number | null
  expires_at?: number | null
}
type MeituanJob = {
  id: string
  status: 'running' | 'success' | 'failed'
  code?: string
  message?: string
  started_at?: number | null
  finished_at?: number | null
}
type MeituanVerification = {
  id: string
  kind: 'send' | 'code'
  rejected?: boolean
  expires_at?: number | null
}
type MeituanSettings = {
  configured: boolean
  account: string
  login_method?: MeituanLoginMethod
  has_password: boolean
  connected: boolean
  last_login_at: number | null
  session: MeituanSession
  job: MeituanJob | null
  verification: MeituanVerification | null
}
type MeituanSaveRequest = {
  login_method?: MeituanLoginMethod
  account: string
  password?: string
  prepare_login?: boolean
  interactive_verification?: boolean
  accept_terms?: boolean
}
type MeituanRefreshRequest = {
  interactive_verification?: boolean
  accept_terms?: boolean
}
type MeituanVerificationRequest =
  | { id: string; kind: 'send' }
  | { id: string; kind: 'code'; code: string }
type DesktopSpeechApi = {
  start(id: string): Promise<SpeechStartResult>
  append(id: string, samples: Float32Array): void
  stop(id: string): Promise<SpeechStopResult>
  cancel(id: string): void
  onStatus(callback: (status: SpeechStatus) => void): () => void
}

interface Window {
  desktop?: {
    updates: {
      state(): Promise<UpdateStatus>
      check(): Promise<UpdateStatus>
      install(): Promise<UpdateStatus>
      onStatus(callback: (status: UpdateStatus) => void): () => void
    }
    clipboard: {
      writeText(value: string): Promise<void>
    }
    service: {
      request<T>(action: string, value?: unknown): Promise<ServiceResult<T>>
      uploadDroppedFiles?: (files: File[]) => Promise<ServiceResult<{ files: ChatAttachment[]; failures: { filename: string; message: string }[]; canceled?: boolean }>>
      onUploadProgress(callback: (progress: UploadProgress) => void): () => void
    }
    auth: {
      current(): Promise<AuthResult>
      login(value: { username: string; password: string; remember: boolean }): Promise<AuthResult>
      logout(): Promise<AuthResult>
    }
    preferences: {
      read(): Promise<LoginPreferences>
      write(value: LoginPreferences): Promise<void>
    }
    notifications?: {
      showTaskCompleted(value: { title: string; body: string } & NotificationTarget): Promise<{ shown: boolean }>
      clear(): void
      onOpenConversation(callback: (payload: NotificationTarget) => void): () => void
    }
    lifecycle?: {
      onReopen(callback: () => void): () => void
    }
    speech?: DesktopSpeechApi
    minimize(): void
    maximize(): void
    close(): void
    openExternal(url: string): Promise<void>
  }
}
