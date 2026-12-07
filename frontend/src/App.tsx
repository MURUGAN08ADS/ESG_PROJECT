import { type FormEvent, useEffect, useMemo, useState } from "react";
import axios from "axios";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Bot,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  Calculator,
  FileSpreadsheet,
  FileText,
  Leaf,
  LoaderCircle,
  Plus,
  Search,
  ShieldCheck,
  Upload,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

const api = axios.create({ baseURL: import.meta.env.VITE_API_URL || "http://localhost:8000/api" });

type DocumentRow = {
  id: string;
  filename: string;
  status: string;
  evidence_count: number;
  created_at: string;
  company?: string | null;
  reporting_period?: string | null;
};
type Questionnaire = { id: string; name: string; question_count: number };
type Agent = { id: string; name: string; description: string };
type AgentRun = { agent_id: string; status: string; started_at: string; ended_at?: string; duration_ms?: number; error?: string; retry_count: number; output: Record<string, unknown> };
type WorkflowDetail = { id: string; agent_runs: AgentRun[] };
type Workflow = { id: string; status: string; checkpoint: string; objective: string; company?: string | null; reporting_period?: string | null; created_at: string; updated_at: string; report_id?: string };
type Evidence = { id: string; document_id: string; filename: string; source_ref: string; content: string; company?: string | null; reporting_period?: string | null };
type EvidenceReference = { id: string; filename: string; source_ref: string; company?: string | null; reporting_period?: string | null };
type MetricRecord = { id: string; evidence_id: string; filename: string; source_ref: string; metric: string; value: string; unit?: string; reporting_period?: string; facility?: string; boundary?: string; actual_estimated?: string; confidence: number };
type Conflict = { id: string; workflow_id: string; question_id: string; evidence_ids: string[]; reason: string; status: string };
type MonitoringData = { call_count: number; input_tokens: number; output_tokens: number; average_latency_ms: number; estimated_cost: number; failed_agent_runs: number; daily: { day: string; call_count: number; average_latency_ms: number; estimated_cost: number }[]; agent_stats: { agent_id: string; total_runs: number; failed_runs: number; average_duration_ms: number }[] };
type WorkflowCalculationInput = {
  metric: string;
  input_value: number;
  input_unit: string;
  emission_factor?: number;
  factor_input_unit?: string;
  output_unit: string;
  factor_source?: string;
  factor_version?: string;
  calculation_type: string;
  scope_3_category?: string;
  actual_estimated: string;
  boundary?: string;
  reporting_period?: string;
  denominator_value?: number;
  denominator_unit?: string;
  evidence_ids: string[];
};
type CalculationRecord = { id: string; metric: string; inputs: { input_value: number; input_unit: string; emission_factor?: number | null; factor_input_unit?: string; calculation_type?: string; scope_3_category?: string; actual_estimated?: string; boundary?: string; denominator_value?: number; denominator_unit?: string; evidence_ids: string[] }; result: number; unit: string; factor_source: string; factor_version: string; formula: string; status?: string };
type Answer = {
  id?: string;
  question: string;
  answer: string;
  confidence: number;
  status: string;
  verification: string;
  evidence_ids: string[];
  reporting_period?: string | null;
  unit?: string | null;
  evidence_refs?: EvidenceReference[];
};
type ReviewAction = "save" | "approve" | "reject";

const navItems = [
  { name: "Overview", icon: Activity },
  { name: "Documents", icon: FileText },
  { name: "Questionnaires", icon: FileSpreadsheet },
  { name: "AI Agents", icon: Bot },
  { name: "Evidence", icon: Search },
  { name: "Calculations", icon: Calculator },
  { name: "Conflicts", icon: AlertTriangle },
  { name: "Monitoring", icon: Activity },
  { name: "Reports", icon: ShieldCheck },
];

function App() {
  const [page, setPage] = useState("Overview");
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [questionnaires, setQuestionnaires] = useState<Questionnaire[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [metricRecords, setMetricRecords] = useState<MetricRecord[]>([]);
  const [conflicts, setConflicts] = useState<Conflict[]>([]);
  const [monitoring, setMonitoring] = useState<MonitoringData>({ call_count: 0, input_tokens: 0, output_tokens: 0, average_latency_ms: 0, estimated_cost: 0, failed_agent_runs: 0, daily: [], agent_stats: [] });
  const [calculations, setCalculations] = useState<CalculationRecord[]>([]);
  const [answers, setAnswers] = useState<Answer[]>([]);
  const [selectedQuestionnaire, setSelectedQuestionnaire] = useState("");
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [objective, setObjective] = useState("");
  const [company, setCompany] = useState("");
  const [reportingPeriod, setReportingPeriod] = useState("");
  const [uploadCompany, setUploadCompany] = useState("");
  const [uploadPeriod, setUploadPeriod] = useState("");
  const [selectedWorkflowDetail, setSelectedWorkflowDetail] = useState<WorkflowDetail | null>(null);
  const [questionText, setQuestionText] = useState("");
  const [questionnaireName, setQuestionnaireName] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const loadData = async () => {
    try {
      const [docs, forms, agentList, runs, evidenceList, metricList, conflictList, monitoringData, calculationList] = await Promise.all([
        api.get<DocumentRow[]>("/documents"),
        api.get<Questionnaire[]>("/questionnaires"),
        api.get<Agent[]>("/agents"),
        api.get<Workflow[]>("/workflows"),
        api.get<Evidence[]>("/evidence"),
        api.get<MetricRecord[]>("/metrics"),
        api.get<Conflict[]>("/conflicts"),
        api.get<MonitoringData>("/monitoring"),
        api.get<CalculationRecord[]>("/calculations"),
      ]);
      setDocuments(docs.data);
      setQuestionnaires(forms.data);
      setAgents(agentList.data);
      setWorkflows(runs.data);
      setEvidence(evidenceList.data);
      setMetricRecords(metricList.data);
      setConflicts(conflictList.data);
      setMonitoring(monitoringData.data);
      setCalculations(calculationList.data);
      setError("");
    } catch {
      setError("Could not reach the API. Start the backend and retry.");
    }
  };

  useEffect(() => {
    void loadData();
  }, []);

  const metrics = useMemo(() => {
    const completeRuns = workflows.filter((item) => item.status === "completed").length;
    return [
      { label: "Documents processed", value: documents.length, delta: `${documents.reduce((n, d) => n + d.evidence_count, 0)} evidence records`, color: "mint" },
      { label: "Metric records", value: metricRecords.length, delta: `${evidence.length} traceable evidence excerpts`, color: "blue" },
      { label: "Questionnaires", value: questionnaires.length, delta: `${completeRuns} completed workflows`, color: "peach" },
      { label: "Registered agents", value: agents.length, delta: "Orchestrated components", color: "lilac" },
    ];
  }, [agents.length, documents, evidence.length, metricRecords.length, questionnaires.length, workflows]);

  const uploadDocument = async (file?: File, documentCompany?: string, documentPeriod?: string) => {
    if (!file) return;
    setBusy(true);
    setNotice("");
    try {
      const data = new FormData();
      data.append("file", file);
      if (documentCompany?.trim()) data.append("company", documentCompany.trim());
      if (documentPeriod?.trim()) data.append("reporting_period", documentPeriod.trim());
      const result = await api.post("/documents/upload", data);
      setSelectedDocumentIds((current) => [...current, result.data.id]);
      setNotice(`${result.data.filename} processed with ${result.data.evidence_count} evidence records.`);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  };

  const uploadQuestionnaire = async (file?: File) => {
    if (!file) return;
    setBusy(true);
    try {
      const data = new FormData();
      data.append("file", file);
      const result = await api.post("/questionnaires/upload", data);
      setSelectedQuestionnaire(result.data.id);
      setNotice(`Imported ${result.data.question_count} questions.`);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  };

  const createQuestionnaire = async () => {
    const questions = questionText.split("\n").map((question) => question.trim()).filter(Boolean);
    if (!questionnaireName.trim() || !questions.length) {
      setError("Add a questionnaire name and at least one question.");
      return;
    }
    setBusy(true);
    try {
      const result = await api.post("/questionnaires", { name: questionnaireName, questions });
      setSelectedQuestionnaire(result.data.id);
      setQuestionnaireName("");
      setQuestionText("");
      setNotice(`Created questionnaire with ${questions.length} questions.`);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  };

  const runWorkflow = async (calculationInputs: WorkflowCalculationInput[] = []) => {
    if (!selectedQuestionnaire || !objective.trim()) {
      setError("Choose a questionnaire and provide a reporting objective.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await api.post("/workflows/start", {
        objective,
        questionnaire_id: selectedQuestionnaire,
        document_ids: selectedDocumentIds,
        company: company.trim() || null,
        reporting_period: reportingPeriod.trim() || null,
        calculation_inputs: calculationInputs,
      });
      setNotice(`Workflow ${result.data.status}. ${result.data.error || ""}`);
      const detail = await api.get(`/workflows/${result.data.id}`);
      setAnswers(detail.data.answers || []);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  };

  const retryWorkflow = async (workflowId: string) => {
    setBusy(true);
    try {
      const result = await api.post(`/workflows/${workflowId}/resume`);
      setNotice(`Workflow ${result.data.status}. ${result.data.error || ""}`);
      const detail = await api.get(`/workflows/${workflowId}`);
      setAnswers(detail.data.answers || []);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    } finally {
      setBusy(false);
    }
  };

  const loadAnswers = async (questionnaireId: string) => {
    setSelectedQuestionnaire(questionnaireId);
    try {
      const result = await api.get<Answer[]>(`/questionnaires/${questionnaireId}/answers`);
      setAnswers(result.data);
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  };

  const loadWorkflowDetail = async (workflowId: string) => {
    try {
      const result = await api.get<WorkflowDetail>(`/workflows/${workflowId}`);
      setSelectedWorkflowDetail(result.data);
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  };

  const resolveConflict = async (conflictId: string) => {
    try {
      await api.post(`/conflicts/${conflictId}/resolve`);
      setNotice("Conflict marked as reviewed. This does not select or alter an answer.");
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  };

  const reviewAnswer = async (answerId: string, action: ReviewAction, answer: string) => {
    try {
      await api.post(`/answers/${answerId}/review`, { action, answer });
      setNotice(`Answer ${action === "save" ? "saved for review" : `${action}d`}.`);
      if (selectedQuestionnaire) await loadAnswers(selectedQuestionnaire);
      await loadData();
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  };

  const calculationSaved = async () => {
    setNotice("Calculation saved with its supplied factor source and version.");
    await loadData();
  };

  const toggleDocument = (documentId: string) => {
    setSelectedDocumentIds((current) => current.includes(documentId)
      ? current.filter((id) => id !== documentId)
      : [...current, documentId]);
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><Leaf size={18} /></div><span>evergreen<span className="brand-dot">.</span></span></div>
        <div className="org-switch"><div className="org-icon">N</div><div><strong>Northstar Group</strong><small>Workspace</small></div><ChevronRight size={15} /></div>
        <div className="nav-caption">WORKSPACE</div>
        <nav>
          {navItems.map(({ name, icon: Icon }) => (
            <button key={name} className={`nav-item ${page === name ? "active" : ""}`} onClick={() => setPage(name)}>
              <Icon size={17} strokeWidth={1.8} /><span>{name}</span>{name === "Conflicts" && <span className="nav-count">!</span>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="plan-card"><div className="plan-icon"><CircleHelp size={16} /></div><strong>Evidence-first reporting</strong><p>Answers stay linked to sources. Unsupported values are left blank.</p></div>
          <div className="profile"><div className="avatar">ES</div><div><strong>ESG Analyst</strong><small>Local workspace</small></div><ChevronRight size={14} /></div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb">Workspace <ChevronRight size={14} /> <strong>{page}</strong></div>
          <div className="top-actions"><span className="api-state"><span className="pulse-dot" /> Local API</span><button className="icon-btn" aria-label="Help"><CircleHelp size={18} /></button><div className="avatar small">ES</div></div>
        </header>
        <div className="page-content">
          <div className="page-heading">
            <div><p className="eyebrow">SUSTAINABILITY INTELLIGENCE</p><h1>{page === "Overview" ? "Good morning, Analyst" : page}</h1><p className="subtitle">{page === "Overview" ? "A clear view of your reporting evidence and workflow activity." : pageDescription(page)}</p></div>
            <button className="button button-dark" onClick={() => setPage("Questionnaires")}><Plus size={16} /> New workflow</button>
          </div>

          {(error || notice) && <div className={`notice ${error ? "notice-error" : ""}`}>{error || notice}<button onClick={() => { setError(""); setNotice(""); }}>Dismiss</button></div>}

          {page === "Overview" && <Overview metrics={metrics} workflows={workflows} documents={documents} onRetry={retryWorkflow} />}
          {page === "Documents" && <Documents documents={documents} busy={busy} company={uploadCompany} reportingPeriod={uploadPeriod} setCompany={setUploadCompany} setReportingPeriod={setUploadPeriod} onUpload={uploadDocument} />}
          {page === "Questionnaires" && (
            <Questionnaires
              questionnaires={questionnaires}
              documents={documents}
              evidence={evidence}
              selected={selectedQuestionnaire}
              selectedDocumentIds={selectedDocumentIds}
              onToggleDocument={toggleDocument}
              objective={objective}
              setObjective={setObjective}
              company={company}
              setCompany={setCompany}
              reportingPeriod={reportingPeriod}
              setReportingPeriod={setReportingPeriod}
              questionnaireName={questionnaireName}
              setQuestionnaireName={setQuestionnaireName}
              questionText={questionText}
              setQuestionText={setQuestionText}
              answers={answers}
              busy={busy}
              onRun={runWorkflow}
              onCreate={createQuestionnaire}
              onUpload={uploadQuestionnaire}
              onSelect={loadAnswers}
              onReview={reviewAnswer}
            />
          )}
          {page === "AI Agents" && <Agents agents={agents} workflows={workflows} detail={selectedWorkflowDetail} onSelectWorkflow={loadWorkflowDetail} />}
          {page === "Evidence" && <EvidenceTable evidence={evidence} metrics={metricRecords} />}
          {page === "Calculations" && <Calculations records={calculations} onSaved={calculationSaved} />}
          {page === "Conflicts" && <Conflicts conflicts={conflicts} evidence={evidence} onResolve={resolveConflict} />}
          {page === "Monitoring" && <Monitoring data={monitoring} workflows={workflows} />}
          {page === "Reports" && <Reports workflows={workflows} />}
        </div>
      </main>
    </div>
  );
}

function Overview({ metrics, workflows, documents, onRetry }: { metrics: { label: string; value: number; delta: string; color: string }[]; workflows: Workflow[]; documents: DocumentRow[]; onRetry: (id: string) => void }) {
  const chartData = Array.from({ length: 7 }, (_, index) => {
    const date = new Date();
    date.setDate(date.getDate() - (6 - index));
    const key = date.toLocaleDateString();
    return {
      day: date.toLocaleDateString(undefined, { weekday: "short" }),
      runs: workflows.filter((workflow) => new Date(workflow.created_at).toLocaleDateString() === key).length,
    };
  });
  return <>
    <section className="metric-grid">
      {metrics.map((metric, index) => <article className="metric-card" key={metric.label}><div className="metric-top"><span>{metric.label}</span><span className={`metric-icon ${metric.color}`}>{index === 0 ? <FileText size={17} /> : index === 1 ? <Search size={17} /> : index === 2 ? <FileSpreadsheet size={17} /> : <Bot size={17} />}</span></div><strong className="metric-number">{metric.value}</strong><span className="metric-note">{metric.delta}</span></article>)}
    </section>
    <section className="content-grid">
      <article className="panel activity-panel">
        <div className="panel-heading"><div><h2>Workflow activity</h2><p>Execution history from your local workspace</p></div><span className="period-chip">Last 7 days</span></div>
        <div className="chart-wrap"><ResponsiveContainer width="100%" height="100%"><AreaChart data={chartData} margin={{ top: 8, right: 12, left: -20, bottom: 0 }}><defs><linearGradient id="runFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#2b8069" stopOpacity={0.2} /><stop offset="100%" stopColor="#2b8069" stopOpacity={0.01} /></linearGradient></defs><CartesianGrid stroke="#edf0eb" vertical={false} /><XAxis dataKey="day" tickLine={false} axisLine={false} tick={{ fill: "#919994", fontSize: 11 }} /><YAxis allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: "#919994", fontSize: 11 }} /><Tooltip /><Area type="monotone" dataKey="runs" stroke="#347e6b" strokeWidth={2.5} fill="url(#runFill)" /></AreaChart></ResponsiveContainer></div>
        <div className="chart-legend"><span><i /> Workflow runs</span><span>Stored checkpoints · SQLite</span></div>
      </article>
      <article className="panel recent-panel"><div className="panel-heading"><div><h2>Recent workflows</h2><p>Latest activity and checkpoint</p></div><button className="text-button">View all <ArrowUpRight size={14} /></button></div>
        {workflows.length ? workflows.slice(0, 5).map((workflow) => <div className="workflow-row" key={workflow.id}><div className={`status-icon ${workflow.status}`}><Activity size={15} /></div><div className="workflow-info"><strong>{workflow.objective}</strong><small>{workflow.checkpoint}</small></div><Status value={workflow.status} />{workflow.status === "failed" && <button className="mini-link" onClick={() => onRetry(workflow.id)}>Resume</button>}</div>) : <EmptyState title="No workflow runs yet" text="Add a questionnaire and start an evidence-backed workflow." />}
      </article>
    </section>
    <section className="panel bottom-panel"><div className="panel-heading"><div><h2>Recently added documents</h2><p>Uploaded files and extracted source records</p></div><span className="mini-count">{documents.length} files</span></div>
      {documents.length ? <div className="table-scroll"><table><thead><tr><th>DOCUMENT</th><th>TYPE</th><th>STATUS</th><th>EVIDENCE</th><th>ADDED</th></tr></thead><tbody>{documents.slice(0, 5).map((document) => <tr key={document.id}><td><div className="file-name"><span className="file-icon"><FileText size={16} /></span><strong>{document.filename}</strong></div></td><td>{document.filename.split(".").pop()?.toUpperCase()}</td><td><Status value={document.status} /></td><td>{document.evidence_count}</td><td>{new Date(document.created_at).toLocaleDateString()}</td></tr>)}</tbody></table></div> : <EmptyState title="No documents uploaded" text="Upload a sustainability report, workbook, or other supported file." />}
    </section>
  </>;
}

function Documents({ documents, busy, company, reportingPeriod, setCompany, setReportingPeriod, onUpload }: {
  documents: DocumentRow[];
  busy: boolean;
  company: string;
  reportingPeriod: string;
  setCompany: (value: string) => void;
  setReportingPeriod: (value: string) => void;
  onUpload: (file?: File, company?: string, reportingPeriod?: string) => void;
}) {
  return <section className="panel section-panel"><div className="panel-heading"><div><h2>Document library</h2><p>PDF, Excel, Word, text and CSV · 20 MB maximum</p></div><label className="button button-dark"><Upload size={15} /> Upload document<input hidden type="file" accept=".pdf,.xlsx,.xlsm,.docx,.txt,.csv" disabled={busy} onChange={(event) => onUpload(event.target.files?.[0], company, reportingPeriod)} /></label></div>
    <div className="field-pair"><div><label className="field-label">Company (optional)</label><input value={company} onChange={(event) => setCompany(event.target.value)} placeholder="e.g. Northstar Group" /></div><div><label className="field-label">Reporting period (optional)</label><input value={reportingPeriod} onChange={(event) => setReportingPeriod(event.target.value)} placeholder="e.g. FY2025" /></div></div>
    <div className="drop-zone"><div className="upload-icon"><Upload size={20} /></div><strong>Upload source documents</strong><span>Files are parsed locally and saved in this workspace.</span><label className="button button-light">Choose files<input hidden type="file" accept=".pdf,.xlsx,.xlsm,.docx,.txt,.csv" disabled={busy} onChange={(event) => onUpload(event.target.files?.[0], company, reportingPeriod)} /></label></div>
    <div className="table-scroll"><table><thead><tr><th>DOCUMENT</th><th>COMPANY</th><th>PERIOD</th><th>STATUS</th><th>EVIDENCE RECORDS</th><th>DATE ADDED</th></tr></thead><tbody>{documents.map((document) => <tr key={document.id}><td><div className="file-name"><span className="file-icon"><FileText size={16} /></span><strong>{document.filename}</strong></div></td><td>{document.company || "Not set"}</td><td>{document.reporting_period || "Not set"}</td><td><Status value={document.status} /></td><td>{document.evidence_count}</td><td>{new Date(document.created_at).toLocaleString()}</td></tr>)}</tbody></table></div>
    {!documents.length && <EmptyState title="Your library is empty" text="Upload the reports and workbooks that support your answers." />}
  </section>;
}

function Questionnaires(props: {
  questionnaires: Questionnaire[]; documents: DocumentRow[]; evidence: Evidence[]; selected: string; selectedDocumentIds: string[]; onToggleDocument: (id: string) => void;
  objective: string; setObjective: (value: string) => void;
  company: string; setCompany: (value: string) => void;
  reportingPeriod: string; setReportingPeriod: (value: string) => void;
  questionnaireName: string; setQuestionnaireName: (value: string) => void; questionText: string; setQuestionText: (value: string) => void;
  answers: Answer[]; busy: boolean; onRun: (calculationInputs: WorkflowCalculationInput[]) => void; onCreate: () => void; onUpload: (file?: File) => void; onSelect: (id: string) => void;
  onReview: (answerId: string, action: ReviewAction, answer: string) => void;
}) {
  const [includeCalculation, setIncludeCalculation] = useState(false);
  const [calculationMetric, setCalculationMetric] = useState("");
  const [calculationType, setCalculationType] = useState("scope_1");
  const [calculationValue, setCalculationValue] = useState("");
  const [calculationUnit, setCalculationUnit] = useState("");
  const [emissionFactor, setEmissionFactor] = useState("");
  const [factorInputUnit, setFactorInputUnit] = useState("");
  const [outputUnit, setOutputUnit] = useState("tCO2e");
  const [factorSource, setFactorSource] = useState("");
  const [factorVersion, setFactorVersion] = useState("");
  const [scope3Category, setScope3Category] = useState("");
  const [denominatorValue, setDenominatorValue] = useState("");
  const [denominatorUnit, setDenominatorUnit] = useState("");
  const [calculationBasis, setCalculationBasis] = useState("actual");
  const [calculationBoundary, setCalculationBoundary] = useState("");
  const [calculationEvidenceIds, setCalculationEvidenceIds] = useState<string[]>([]);
  const [calculationError, setCalculationError] = useState("");
  const selectedEvidence = props.evidence.filter((item) => props.selectedDocumentIds.includes(item.document_id));
  const selectedCalculationEvidenceIds = calculationEvidenceIds.filter((id) => selectedEvidence.some((item) => item.id === id));
  const toggleCalculationEvidence = (id: string) => {
    setCalculationEvidenceIds((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
  };
  const handleRun = () => {
    setCalculationError("");
    if (!includeCalculation) {
      props.onRun([]);
      return;
    }
    const value = Number(calculationValue);
    const factor = Number(emissionFactor);
    if (!calculationMetric.trim() || !calculationValue.trim() || !calculationUnit.trim() || !Number.isFinite(value) || value < 0 || !selectedCalculationEvidenceIds.length) {
      setCalculationError("Enter a metric, non-negative value and unit, and cite at least one selected evidence record.");
      return;
    }
    if (calculationType === "scope_3" && !scope3Category.trim()) {
      setCalculationError("Scope 3 calculations require a category.");
      return;
    }
    if (calculationType === "intensity") {
      const denominator = Number(denominatorValue);
      if (!Number.isFinite(denominator) || denominator <= 0 || !denominatorUnit.trim()) {
        setCalculationError("Intensity calculations require a positive denominator and its unit.");
        return;
      }
    } else if (!emissionFactor.trim() || !Number.isFinite(factor) || factor < 0 || !factorSource.trim() || !factorVersion.trim()) {
      setCalculationError("Provide a non-negative emission factor and its source and version.");
      return;
    }
    props.onRun([{
      metric: calculationMetric.trim(),
      input_value: value,
      input_unit: calculationUnit.trim(),
      emission_factor: calculationType === "intensity" ? undefined : factor,
      factor_input_unit: calculationType === "intensity" ? undefined : (factorInputUnit.trim() || calculationUnit.trim()),
      output_unit: outputUnit.trim() || "tCO2e",
      factor_source: calculationType === "intensity" ? undefined : factorSource.trim(),
      factor_version: calculationType === "intensity" ? undefined : factorVersion.trim(),
      calculation_type: calculationType,
      scope_3_category: calculationType === "scope_3" ? scope3Category.trim() : undefined,
      actual_estimated: calculationBasis,
      boundary: calculationBoundary.trim() || undefined,
      reporting_period: props.reportingPeriod.trim() || undefined,
      denominator_value: calculationType === "intensity" ? Number(denominatorValue) : undefined,
      denominator_unit: calculationType === "intensity" ? denominatorUnit.trim() : undefined,
      evidence_ids: selectedCalculationEvidenceIds,
    }]);
  };
  return <div className="content-grid forms-grid">
    <section className="panel section-panel"><div className="panel-heading"><div><h2>Start a reporting workflow</h2><p>Objective → evidence retrieval → cited draft answers</p></div><Bot size={19} className="muted-icon" /></div>
      <label className="field-label">Questionnaire</label><select value={props.selected} onChange={(event) => props.onSelect(event.target.value)}><option value="">Select a questionnaire</option>{props.questionnaires.map((item) => <option value={item.id} key={item.id}>{item.name} ({item.question_count})</option>)}</select>
      <label className="field-label">Reporting objective</label><textarea rows={4} value={props.objective} onChange={(event) => props.setObjective(event.target.value)} placeholder="e.g. Prepare the FY2025 emissions questionnaire for Northstar Group." />
      <div className="field-pair"><div><label className="field-label">Company filter</label><input value={props.company} onChange={(event) => props.setCompany(event.target.value)} placeholder="Must match document metadata" /></div><div><label className="field-label">Reporting period filter</label><input value={props.reportingPeriod} onChange={(event) => props.setReportingPeriod(event.target.value)} placeholder="e.g. FY2025" /></div></div>
      <label className="field-label">Source documents (select matching company and period)</label>
      <div className="document-select-list">{props.documents.length ? props.documents.map((document) => <label className="document-select" key={document.id}><input type="checkbox" checked={props.selectedDocumentIds.includes(document.id)} onChange={() => props.onToggleDocument(document.id)} /><span>{document.filename}<small>{document.evidence_count} evidence records</small></span></label>) : <span className="helper-text">Upload source documents first, or provide an explicit public URL in the objective.</span>}</div>
      <div className="helper-text">Public URLs are retrieved only when explicitly supplied and permitted by robots.txt.</div>
      <label className="document-select"><input type="checkbox" checked={includeCalculation} onChange={(event) => setIncludeCalculation(event.target.checked)} /><span>Include a deterministic calculation<small>Uses only cited evidence and a supplied factor (except intensity calculations).</small></span></label>
      {includeCalculation && <div className="calculation-input-panel">
        <label className="field-label">Calculation metric</label><input value={calculationMetric} onChange={(event) => setCalculationMetric(event.target.value)} placeholder="e.g. Scope 2 electricity emissions" />
        <label className="field-label">Calculation type</label><select value={calculationType} onChange={(event) => setCalculationType(event.target.value)}><option value="scope_1">Scope 1 emissions</option><option value="scope_2">Scope 2 emissions</option><option value="scope_3">Scope 3 emissions</option><option value="intensity">Emissions intensity</option></select>
        {calculationType === "scope_3" && <><label className="field-label">Scope 3 category</label><input value={scope3Category} onChange={(event) => setScope3Category(event.target.value)} placeholder="Category 1 - Purchased goods and services" /></>}
        <div className="input-pair"><div><label className="field-label">{calculationType === "intensity" ? "Emissions value" : "Activity value"}</label><input type="number" min="0" step="any" value={calculationValue} onChange={(event) => setCalculationValue(event.target.value)} /></div><div><label className="field-label">{calculationType === "intensity" ? "Emissions unit" : "Activity unit"}</label><input value={calculationUnit} onChange={(event) => setCalculationUnit(event.target.value)} placeholder={calculationType === "intensity" ? "tCO2e" : "kWh"} /></div></div>
        {calculationType === "intensity" ? <div className="input-pair"><div><label className="field-label">Denominator value</label><input type="number" min="0" step="any" value={denominatorValue} onChange={(event) => setDenominatorValue(event.target.value)} /></div><div><label className="field-label">Denominator unit</label><input value={denominatorUnit} onChange={(event) => setDenominatorUnit(event.target.value)} placeholder="USD or employee" /></div></div> : <>
          <label className="field-label">Emission factor</label><input type="number" min="0" step="any" value={emissionFactor} onChange={(event) => setEmissionFactor(event.target.value)} />
          <label className="field-label">Factor activity unit (optional)</label><input value={factorInputUnit} onChange={(event) => setFactorInputUnit(event.target.value)} placeholder={calculationUnit || "MWh"} />
          <div className="input-pair"><div><label className="field-label">Factor source</label><input value={factorSource} onChange={(event) => setFactorSource(event.target.value)} placeholder="Publisher or source URL" /></div><div><label className="field-label">Factor version</label><input value={factorVersion} onChange={(event) => setFactorVersion(event.target.value)} placeholder="Version/year" /></div></div>
        </>}
        <label className="field-label">Output unit</label><input value={outputUnit} onChange={(event) => setOutputUnit(event.target.value)} />
        <div className="input-pair"><div><label className="field-label">Value basis</label><select value={calculationBasis} onChange={(event) => setCalculationBasis(event.target.value)}><option value="actual">Actual</option><option value="estimated">Estimated</option></select></div><div><label className="field-label">Boundary (optional)</label><input value={calculationBoundary} onChange={(event) => setCalculationBoundary(event.target.value)} placeholder="e.g. operational" /></div></div>
        <label className="field-label">Cited evidence records</label>
        {selectedEvidence.length ? <div className="document-select-list">{selectedEvidence.map((item) => <label className="document-select" key={item.id}><input type="checkbox" checked={calculationEvidenceIds.includes(item.id)} onChange={() => toggleCalculationEvidence(item.id)} /><span>{item.filename} · {item.source_ref}<small>{item.content.slice(0, 180)}</small></span></label>)}</div> : <div className="helper-text">Select source documents above to choose calculation evidence.</div>}
        {calculationError && <div className="notice notice-error">{calculationError}</div>}
      </div>}
      <button className="button button-green full-width" onClick={handleRun} disabled={props.busy}><PlayIcon busy={props.busy} /> {props.busy ? "Running workflow…" : "Run workflow"}</button>
      <div className="form-divider"><span>OR</span></div>
      <label className="field-label">Import questionnaire</label><label className="upload-inline"><Upload size={15} /><span>Choose CSV or XLSX file</span><input hidden type="file" accept=".csv,.xlsx,.xlsm" disabled={props.busy} onChange={(event) => props.onUpload(event.target.files?.[0])} /></label>
      <label className="field-label">Create from questions</label><input value={props.questionnaireName} onChange={(event) => props.setQuestionnaireName(event.target.value)} placeholder="Questionnaire name" />
      <textarea rows={4} value={props.questionText} onChange={(event) => props.setQuestionText(event.target.value)} placeholder={"One question per line\nWhat was Scope 1 emissions for FY2025?"} />
      <button className="button button-light full-width" onClick={props.onCreate} disabled={props.busy}><Plus size={15} /> Save questionnaire</button>
    </section>
    <section className="panel section-panel answers-panel"><div className="panel-heading"><div><h2>Questionnaire answers</h2><p>Draft answers cite uploaded evidence; missing evidence stays blank.</p></div><span className="mini-count">{props.answers.length} rows</span></div>
      {props.answers.length ? props.answers.map((answer) => <AnswerCard answer={answer} key={answer.id || answer.question} onReview={props.onReview} />) : <EmptyState title="Answers will appear here" text="Run a workflow to see cited answers and verification status." />}
    </section>
  </div>;
}

function AnswerCard({ answer, onReview }: { answer: Answer; onReview: (id: string, action: ReviewAction, value: string) => void }) {
  const [draft, setDraft] = useState(answer.answer);
  useEffect(() => setDraft(answer.answer), [answer.answer]);
  return <article className="answer-card">
    <div className="answer-header"><strong>{answer.question}</strong><Status value={answer.status} /></div>
    <textarea rows={2} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="No evidence-backed answer." />
    <div className="answer-foot"><span>{Math.round(answer.confidence * 100)}% confidence</span><span>{answer.evidence_ids?.length || 0} evidence refs</span></div>
    {(answer.reporting_period || answer.unit) && <small>{answer.reporting_period || "Period not set"}{answer.unit ? ` · ${answer.unit}` : ""}</small>}
    <small>{answer.verification}</small>
    {answer.evidence_refs?.map((reference) => <small className="answer-source" key={reference.id}>{reference.filename} · {reference.source_ref}</small>)}
    {answer.id && <div className="answer-actions">
      <button className="button button-light" onClick={() => onReview(answer.id!, "save", draft)}>Save correction</button>
      <button className="button button-green" disabled={!answer.evidence_ids.length || !draft.trim()} onClick={() => onReview(answer.id!, "approve", draft)}>Approve</button>
      <button className="mini-link" onClick={() => onReview(answer.id!, "reject", draft)}>Reject</button>
    </div>}
  </article>;
}

function Agents({ agents, workflows, detail, onSelectWorkflow }: {
  agents: Agent[];
  workflows: Workflow[];
  detail: WorkflowDetail | null;
  onSelectWorkflow: (id: string) => void;
}) {
  const runs = new Map((detail?.agent_runs || []).map((run) => [run.agent_id, run]));
  return <section className="panel section-panel">
    <div className="panel-heading"><div><h2>Agent registry and execution timeline</h2><p>Choose a workflow to inspect persisted status, duration, retries, and structured node output.</p></div><span className="mini-count">{agents.length} registered nodes</span></div>
    <label className="field-label">Workflow run</label>
    <select value={detail?.id || ""} onChange={(event) => event.target.value && onSelectWorkflow(event.target.value)}><option value="">Select a workflow</option>{workflows.map((workflow) => <option value={workflow.id} key={workflow.id}>{workflow.objective} · {new Date(workflow.created_at).toLocaleString()}</option>)}</select>
    {detail && <div className="execution-timeline">{agents.map((agent, index) => {
      const run = runs.get(agent.id);
      return <article className="execution-step" key={agent.id}>
        <div className={`agent-number agent-${index % 4}`}>{String(index + 1).padStart(2, "0")}</div>
        <div className="execution-step-info"><strong>{agent.name}</strong><small>{run ? `${run.duration_ms ?? 0} ms · retry count ${run.retry_count}` : "No recorded execution"}</small>{run?.output && <code>{JSON.stringify(run.output)}</code>}{run?.error && <small className="error-text">{run.error}</small>}</div>
        <Status value={run?.status || "not_run"} />
      </article>;
    })}</div>}
    <div className="agent-grid">{agents.map((agent, index) => {
      const run = runs.get(agent.id);
      return <article className="agent-card" key={agent.id}><div className="agent-card-top"><span className={`agent-number agent-${index % 4}`}>{String(index + 1).padStart(2, "0")}</span><Status value={run?.status || "registered"} /></div><h3>{agent.name}</h3><p>{agent.description}</p><span className="agent-id">{agent.id}</span></article>;
    })}</div>
  </section>;
}

function EvidenceTable({ evidence, metrics }: { evidence: Evidence[]; metrics: MetricRecord[] }) {
  return <>
    <section className="panel section-panel"><div className="panel-heading"><div><h2>Extracted metric records</h2><p>Conservative label/value parsing; review each field against its evidence source.</p></div><span className="mini-count">{metrics.length} records</span></div>{metrics.length ? <div className="table-scroll"><table><thead><tr><th>METRIC</th><th>VALUE</th><th>PERIOD</th><th>FACILITY / BOUNDARY</th><th>BASIS</th><th>SOURCE</th><th>CONFIDENCE</th></tr></thead><tbody>{metrics.map((item) => <tr key={item.id}><td><strong>{item.metric}</strong></td><td>{item.value} {item.unit || ""}</td><td>{item.reporting_period || "Not identified"}</td><td>{[item.facility, item.boundary].filter(Boolean).join(" / ") || "Not identified"}</td><td>{item.actual_estimated || "Not identified"}</td><td>{item.filename} · {item.source_ref}</td><td>{Math.round(item.confidence * 100)}%</td></tr>)}</tbody></table></div> : <EmptyState title="No structured metrics detected" text="The MVP extracts metrics when a source line clearly labels a numeric value and unit." />}</section>
    <section className="panel section-panel"><div className="panel-heading"><div><h2>Evidence library</h2><p>Source excerpts with document and page, sheet, or cell references</p></div><span className="mini-count">{evidence.length} records</span></div>{evidence.length ? <div className="evidence-list">{evidence.map((item) => <article className="evidence-card" key={item.id}><div className="evidence-top"><div className="file-name"><span className="file-icon"><FileText size={16} /></span><strong>{item.filename}</strong></div><code>{item.source_ref}</code></div><small>{item.company || "Company not set"} · {item.reporting_period || "Period not set"}</small><p>{item.content}</p><small>Evidence ID · {item.id}</small></article>)}</div> : <EmptyState title="Evidence appears after upload" text="Source excerpts are stored with stable IDs for citation." />}</section>
  </>;
}

function Conflicts({ conflicts, evidence, onResolve }: { conflicts: Conflict[]; evidence: Evidence[]; onResolve: (id: string) => void }) {
  const open = conflicts.filter((conflict) => conflict.status === "needs_review");
  const evidenceById = new Map(evidence.map((item) => [item.id, item]));
  return <section className="panel section-panel"><div className="panel-heading"><div><h2>Conflict review</h2><p>Potential mismatches require human review. Review sources before marking a conflict as reviewed.</p></div><AlertTriangle size={18} className="muted-icon" /></div>{open.length ? open.map((conflict) => <article className="evidence-card" key={conflict.id}><div className="evidence-top"><strong>Question {conflict.question_id}</strong><Status value={conflict.status} /></div><p>{conflict.reason}</p>{conflict.evidence_ids.map((id) => { const item = evidenceById.get(id); return <div className="conflict-source" key={id}><small>Evidence ID · {id}</small>{item ? <><small>{item.filename} · {item.source_ref} · {item.company || "Company not set"} · {item.reporting_period || "Period not set"}</small><p>{item.content}</p></> : <small>Source excerpt is no longer available.</small>}</div> })}<div className="conflict-actions"><button className="button button-light" onClick={() => onResolve(conflict.id)}>Mark reviewed</button></div></article>) : <EmptyState title="No unresolved conflicts" text="Potential conflicts found during verification will be listed here with their source references." />}</section>;
}

function Calculations({ records, onSaved }: { records: CalculationRecord[]; onSaved: () => void }) {
  const [metric, setMetric] = useState("");
  const [inputValue, setInputValue] = useState("");
  const [inputUnit, setInputUnit] = useState("");
  const [factor, setFactor] = useState("");
  const [factorInputUnit, setFactorInputUnit] = useState("");
  const [calculationType, setCalculationType] = useState("scope_1");
  const [scope3Category, setScope3Category] = useState("");
  const [basis, setBasis] = useState("actual");
  const [boundary, setBoundary] = useState("");
  const [denominatorValue, setDenominatorValue] = useState("");
  const [denominatorUnit, setDenominatorUnit] = useState("");
  const [outputUnit, setOutputUnit] = useState("tCO2e");
  const [source, setSource] = useState("");
  const [version, setVersion] = useState("");
  const [evidenceIds, setEvidenceIds] = useState("");
  const [error, setError] = useState("");

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    try {
      await api.post("/calculations", {
        metric,
        input_value: Number(inputValue),
        input_unit: inputUnit,
        emission_factor: calculationType === "intensity" ? null : Number(factor),
        factor_input_unit: factorInputUnit || inputUnit,
        output_unit: outputUnit,
        factor_source: source || null,
        factor_version: version || null,
        calculation_type: calculationType,
        scope_3_category: scope3Category || null,
        actual_estimated: basis,
        boundary: boundary || null,
        denominator_value: calculationType === "intensity" ? Number(denominatorValue) : null,
        denominator_unit: denominatorUnit || null,
        evidence_ids: evidenceIds.split(",").map((id) => id.trim()).filter(Boolean),
      });
      setMetric("");
      setInputValue("");
      setInputUnit("");
      setFactor("");
      setFactorInputUnit("");
      setScope3Category("");
      setDenominatorValue("");
      setDenominatorUnit("");
      setSource("");
      setVersion("");
      setEvidenceIds("");
      onSaved();
    } catch (requestError) {
      setError(messageFrom(requestError));
    }
  };

  return <div className="content-grid forms-grid">
    <section className="panel section-panel"><div className="panel-heading"><div><h2>Deterministic calculation</h2><p>Python performs the arithmetic and unit conversion using your supplied factor and evidence.</p></div><Calculator size={19} className="muted-icon" /></div>
      <form onSubmit={submit}>
        <label className="field-label">Metric</label><input required value={metric} onChange={(event) => setMetric(event.target.value)} placeholder="e.g. Diesel emissions" />
        <label className="field-label">Calculation</label><select value={calculationType} onChange={(event) => setCalculationType(event.target.value)}><option value="scope_1">Scope 1 emissions</option><option value="scope_2">Scope 2 emissions</option><option value="scope_3">Scope 3 emissions</option><option value="intensity">Emissions intensity</option></select>
        {calculationType === "scope_3" && <><label className="field-label">Scope 3 category</label><input required value={scope3Category} onChange={(event) => setScope3Category(event.target.value)} placeholder="e.g. Category 1 - Purchased goods and services" /></>}
        <div className="input-pair"><div><label className="field-label">{calculationType === "intensity" ? "Emissions value" : "Activity data"}</label><input required type="number" min="0" step="any" value={inputValue} onChange={(event) => setInputValue(event.target.value)} /></div><div><label className="field-label">{calculationType === "intensity" ? "Emissions unit" : "Activity unit"}</label><input required value={inputUnit} onChange={(event) => setInputUnit(event.target.value)} placeholder={calculationType === "intensity" ? "tCO2e" : "litre"} /></div></div>
        {calculationType === "intensity" ? <div className="input-pair"><div><label className="field-label">Intensity denominator</label><input required type="number" min="0" step="any" value={denominatorValue} onChange={(event) => setDenominatorValue(event.target.value)} /></div><div><label className="field-label">Denominator unit</label><input required value={denominatorUnit} onChange={(event) => setDenominatorUnit(event.target.value)} placeholder="USD or employee" /></div></div> : <>
          <label className="field-label">Emission factor (output unit per factor unit)</label><input required type="number" min="0" step="any" value={factor} onChange={(event) => setFactor(event.target.value)} />
          <label className="field-label">Factor activity unit (optional; defaults to activity unit)</label><input value={factorInputUnit} onChange={(event) => setFactorInputUnit(event.target.value)} placeholder={inputUnit || "litre"} />
          <label className="field-label">Factor source and version</label><div className="input-pair"><input required value={source} onChange={(event) => setSource(event.target.value)} placeholder="Publisher or source URL" /><input required value={version} onChange={(event) => setVersion(event.target.value)} placeholder="Version/year" /></div>
        </>}
        <label className="field-label">Output emissions unit</label><input required value={outputUnit} onChange={(event) => setOutputUnit(event.target.value)} placeholder="tCO2e" />
        <div className="input-pair"><div><label className="field-label">Value basis</label><select value={basis} onChange={(event) => setBasis(event.target.value)}><option value="actual">Actual</option><option value="estimated">Estimated</option></select></div><div><label className="field-label">Boundary (optional)</label><input value={boundary} onChange={(event) => setBoundary(event.target.value)} placeholder="e.g. operational" /></div></div>
        <label className="field-label">Evidence IDs (optional, comma-separated)</label><input value={evidenceIds} onChange={(event) => setEvidenceIds(event.target.value)} placeholder="IDs from the Evidence page" />
        {error && <div className="notice notice-error">{error}</div>}
        <button className="button button-green full-width" type="submit">Calculate and save lineage</button>
      </form>
    </section>
    <section className="panel section-panel"><div className="panel-heading"><div><h2>Calculation history</h2><p>Each record retains inputs, formula, result, scope, basis and factor reference.</p></div><span className="mini-count">{records.length} saved</span></div>{records.length ? records.map((item) => <article className="answer-card" key={item.id}><div className="answer-header"><strong>{item.metric}</strong><b>{item.result} {item.unit}</b></div><div className="answer-header"><small>{item.inputs.calculation_type?.replace("_", " ")} · {item.inputs.actual_estimated || "basis not set"}{item.inputs.boundary ? ` · ${item.inputs.boundary}` : ""}{item.inputs.scope_3_category ? ` · ${item.inputs.scope_3_category}` : ""}</small><Status value={item.status || "calculated"} /></div><p>{item.formula}</p><small>{item.factor_source} · {item.factor_version}</small>{item.inputs.evidence_ids?.length > 0 && <small className="calc-evidence">Evidence: {item.inputs.evidence_ids.join(", ")}</small>}</article>) : <EmptyState title="No calculations yet" text="Add a sourced factor to create a reproducible calculation record." />}</section>
  </div>;
}

function Monitoring({ data, workflows }: { data: MonitoringData; workflows: Workflow[] }) {
  const cards = [
    ["LLM calls", data.call_count],
    ["Input tokens", data.input_tokens],
    ["Output tokens", data.output_tokens],
    ["Average latency", `${Math.round(data.average_latency_ms)} ms`],
    ["Estimated API cost", `$${data.estimated_cost.toFixed(6)}`],
    ["Failed agent steps", data.failed_agent_runs],
  ];
  return <section className="panel section-panel">
    <div className="panel-heading"><div><h2>Workflow observability</h2><p>Only persisted executions and provider usage are shown; no sample telemetry is fabricated.</p></div></div>
    <div className="monitoring-grid">{cards.map(([label, value]) => <article className="monitoring-card" key={String(label)}><span>{label}</span><strong>{value}</strong></article>)}</div>
    <div className="monitoring-charts">
      <article className="panel chart-panel"><h3>Provider latency by day</h3>{data.daily.length ? <div className="monitoring-chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data.daily}><CartesianGrid stroke="#edf0eb" vertical={false} /><XAxis dataKey="day" tickLine={false} axisLine={false} /><YAxis /><Tooltip /><Line type="monotone" dataKey="average_latency_ms" name="Average latency (ms)" stroke="#397d68" /></LineChart></ResponsiveContainer></div> : <EmptyState title="No LLM call telemetry yet" text="Latency will appear after a hosted model call." />}</article>
      <article className="panel chart-panel"><h3>Estimated API cost by day</h3>{data.daily.length ? <div className="monitoring-chart"><ResponsiveContainer width="100%" height="100%"><AreaChart data={data.daily}><CartesianGrid stroke="#edf0eb" vertical={false} /><XAxis dataKey="day" tickLine={false} axisLine={false} /><YAxis /><Tooltip /><Area type="monotone" dataKey="estimated_cost" name="Estimated cost" stroke="#6889a0" fill="#eaf1f5" /></AreaChart></ResponsiveContainer></div> : <EmptyState title="No cost data yet" text="Cost is recorded only when the provider returns usage and pricing is configured." />}</article>
      <article className="panel chart-panel"><h3>Agent executions</h3>{data.agent_stats.length ? <div className="monitoring-chart"><ResponsiveContainer width="100%" height="100%"><BarChart data={data.agent_stats}><CartesianGrid stroke="#edf0eb" vertical={false} /><XAxis dataKey="agent_id" tickLine={false} axisLine={false} interval={0} angle={-25} textAnchor="end" height={55} /><YAxis allowDecimals={false} /><Tooltip /><Legend /><Bar dataKey="total_runs" name="Runs" fill="#4a8b73" /><Bar dataKey="failed_runs" name="Failed" fill="#d1935d" /></BarChart></ResponsiveContainer></div> : <EmptyState title="No agent runs yet" text="Execution counts will appear after the first workflow." />}</article>
    </div>
    <h2 className="monitoring-title">Recent execution checkpoints</h2>{workflows.length ? workflows.map((workflow) => <div className="workflow-row" key={workflow.id}><div className={`status-icon ${workflow.status}`}><Activity size={15} /></div><div className="workflow-info"><strong>{workflow.objective}</strong><small>{workflow.checkpoint} · {new Date(workflow.updated_at).toLocaleString()}</small></div><Status value={workflow.status} /></div>) : <EmptyState title="No workflow history yet" text="Agent runs and checkpoints will appear after the first workflow." />}
  </section>;
}

function Reports({ workflows }: { workflows: Workflow[] }) {
  const completed = workflows.filter((workflow) => workflow.status === "completed" && workflow.report_id);
  return <section className="panel section-panel"><div className="panel-heading"><div><h2>Generated reports</h2><p>Download completed questionnaire outputs and traceable evidence IDs.</p></div></div>{completed.length ? completed.map((workflow) => <div className="workflow-row report-row" key={workflow.id}><div className="status-icon completed"><CheckCircle2 size={15} /></div><div className="workflow-info"><strong>{workflow.objective}</strong><small>{workflow.id}</small></div><a className="button button-light" href={`${api.defaults.baseURL}/reports/${workflow.report_id}/download?format=json`} target="_blank" rel="noreferrer">JSON <ArrowUpRight size={14} /></a><a className="button button-light" href={`${api.defaults.baseURL}/reports/${workflow.report_id}/download?format=xlsx`}>XLSX <ArrowUpRight size={14} /></a><a className="button button-light" href={`${api.defaults.baseURL}/reports/${workflow.report_id}/download?format=pdf`}>PDF <ArrowUpRight size={14} /></a></div>) : <EmptyState title="No reports generated" text="Complete a workflow to create a downloadable report." />}</section>;
}

function Status({ value }: { value: string }) {
  const normalized = value.replace(/_/g, " ");
  return <span className={`status-pill pill-${value === "completed" || value === "processed" || value === "ready" || value === "draft" ? "green" : value === "failed" || value === "needs_review" || value === "awaiting_review" ? "orange" : "gray"}`}><span />{normalized}</span>;
}

function EmptyState({ title, text }: { title: string; text: string }) {
  return <div className="empty-state"><div className="empty-icon"><FileText size={18} /></div><strong>{title}</strong><p>{text}</p></div>;
}

function PlayIcon({ busy }: { busy: boolean }) {
  return busy ? <LoaderCircle size={16} className="spin" /> : <ArrowUpRight size={16} />;
}

function pageDescription(page: string) {
  const descriptions: Record<string, string> = {
    Documents: "Manage source files and their extracted evidence records.",
    Questionnaires: "Create a questionnaire and run the evidence-backed workflow.",
    "AI Agents": "Inspect the registered components in the workflow.",
    Evidence: "Review source excerpts used to support questionnaire answers.",
    Calculations: "Run reproducible calculations using sourced emission factors.",
    Conflicts: "Review potential inconsistencies flagged for a human decision.",
    Monitoring: "Inspect persisted workflow checkpoints, LLM usage, latency, cost and failures.",
    Reports: "Access completed workflow outputs and evidence references.",
  };
  return descriptions[page] || "Manage your ESG reporting workspace.";
}

function messageFrom(error: unknown) {
  if (axios.isAxiosError(error)) return error.response?.data?.detail || error.message;
  return error instanceof Error ? error.message : "The request failed.";
}

export default App;
