import { DatePipe, TitleCasePipe } from '@angular/common';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, ElementRef, inject, OnInit, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUpRight, Check, ChevronRight, CircleCheck,
  ClipboardList, Clock3, FileText, FlaskConical, Layers3, LayoutDashboard, ListChecks,
  LucideAngularModule, Plus, RotateCcw, Search, Settings2, Sparkles, Workflow, X,
} from 'lucide-angular';
import { firstValueFrom } from 'rxjs';

type Status = 'queued' | 'running' | 'failed' | 'needs_review' | 'complete';
type Page = 'tasks' | 'settings';
type Tab = 'workflow' | 'checklist' | 'draft' | 'revisions';
type FileRole = 'rubric' | 'reference';

interface Revision {
  number: number;
  status: Status;
  stage: string;
  progress: number;
  iteration: number;
  error: string;
  retryable: boolean;
  score: number | null;
  passed: number;
  total: number;
  created: string;
  stages: { id: string; label: string; percent: number }[];
}
interface Task extends Revision {
  id: string;
  title: string;
  kind: string;
  author: string;
  reviewer: string;
  copyedit: string;
}
interface Requirement {
  id: number;
  label: string;
  source: string;
  quote: string;
}
interface TaskDetail extends Task {
  instructions: string;
  files: { role: string; name: string }[];
  requirements: Requirement[];
  checks: (Requirement & { passed: boolean; evidence: string; note: string })[];
  coverage: boolean | null;
  fidelity: boolean | null;
  note: string;
  draft: string;
  edited_blocks: number;
  edit_reverted: boolean;
  reviews: { iteration: number; passed: number; total: number; coverage: boolean; fidelity: boolean }[];
  history: (Revision & { feedback: string })[];
}
interface Workspace { providers: Record<string, string>; stealth: boolean; }

const STATES: Record<Status, string> = {
  queued: 'Queued', running: 'In progress', failed: 'Stage failed',
  needs_review: 'Needs review', complete: 'Complete',
};

@Component({
  selector: 'app-root',
  imports: [DatePipe, TitleCasePipe, FormsModule, LucideAngularModule],
  templateUrl: './app.html',
})
export class App implements OnInit {
  private readonly http = inject(HttpClient);
  private readonly destroy = inject(DestroyRef);
  readonly newDialog = viewChild.required<ElementRef<HTMLDialogElement>>('newDialog');
  readonly icons = {
    ArrowDownToLine, ArrowLeft, ArrowRight, ArrowUpRight, Check, ChevronRight, CircleCheck,
    ClipboardList, Clock3, FileText, FlaskConical, Layers3, LayoutDashboard, ListChecks,
    Plus, RotateCcw, Search, Settings2, Sparkles, Workflow, X,
  };
  readonly states = STATES;
  readonly workspace = signal<Workspace>({ providers: {}, stealth: false });
  readonly providers = computed(() => Object.entries(this.workspace().providers));
  readonly tasks = signal<Task[]>([]);
  readonly selected = signal<TaskDetail | null>(null);
  readonly selectedId = signal<string | null>(null);
  readonly page = signal<Page>('tasks');
  readonly tab = signal<Tab>('workflow');
  readonly filter = signal<'all' | 'active' | 'complete' | 'review'>('all');
  readonly filters = [
    { id: 'all', label: 'All tasks' }, { id: 'active', label: 'In progress' },
    { id: 'complete', label: 'Completed' }, { id: 'review', label: 'Needs attention' },
  ] as const;
  readonly search = signal('');
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly notice = signal('');
  readonly formError = signal('');
  readonly updated = signal(false);
  readonly filtered = computed(() => {
    const query = this.search().trim().toLowerCase();
    const filter = this.filter();
    return this.tasks().filter((task) => task.title.toLowerCase().includes(query) &&
      (filter === 'all' || (filter === 'active' && this.active(task)) ||
      (filter === 'complete' && task.status === 'complete') ||
      (filter === 'review' && ['needs_review', 'failed'].includes(task.status))));
  });
  readonly counts = computed(() => ({
    total: this.tasks().length,
    active: this.tasks().filter((task) => this.active(task)).length,
    ready: this.tasks().filter((task) => task.status === 'complete').length,
    attention: this.tasks().filter((task) => ['needs_review', 'failed'].includes(task.status)).length,
  }));
  readonly tabs: { id: Tab; label: string }[] = [
    { id: 'workflow', label: 'Workflow' }, { id: 'checklist', label: 'Checklist' },
    { id: 'draft', label: 'Deliverable' }, { id: 'revisions', label: 'Revisions' },
  ];
  title = '';
  kind = 'assignment';
  instructions = '';
  author = '';
  reviewer = '';
  copyedit = '';
  comment = '';
  files: { file: File; role: FileRole }[] = [];
  private refreshing = false;

  ngOnInit() {
    void this.initialize();
    const timer = window.setInterval(() => {
      if (!this.busy() && !document.hidden) void this.refresh();
    }, 2000);
    this.destroy.onDestroy(() => window.clearInterval(timer));
  }

  private async initialize() {
    await this.refreshConfiguration();
    await this.refresh();
  }

  async refreshConfiguration() {
    try {
      this.workspace.set(await firstValueFrom(this.http.get<Workspace>('/api/workspace/')));
      this.notice.set('');
    } catch (error) {
      this.notice.set(this.message(error));
    }
  }

  async refresh() {
    if (this.refreshing) return;
    this.refreshing = true;
    const id = this.selectedId();
    try {
      const [list, detail] = await Promise.all([
        firstValueFrom(this.http.get<{ tasks: Task[] }>('/api/tasks/')),
        id ? firstValueFrom(this.http.get<TaskDetail>(`/api/tasks/${id}/`)) : Promise.resolve(null),
      ]);
      if (this.busy()) return;
      this.tasks.set(list.tasks);
      if (detail && this.selectedId() === id) this.selected.set(detail);
      this.updated.set(true);
    } catch (error) {
      this.updated.set(false);
      this.notice.set(this.message(error));
    } finally {
      this.loading.set(false);
      this.refreshing = false;
    }
  }

  home() {
    this.page.set('tasks');
    this.selectedId.set(null);
    this.selected.set(null);
    this.notice.set('');
  }

  settings() {
    this.home();
    this.page.set('settings');
    void this.refreshConfiguration();
  }

  async open(id: string) {
    this.selectedId.set(id);
    this.selected.set(null);
    this.tab.set('workflow');
    this.comment = '';
    this.notice.set('');
    try {
      const task = await firstValueFrom(this.http.get<TaskDetail>(`/api/tasks/${id}/`));
      if (this.selectedId() === id) this.selected.set(task);
    } catch (error) {
      this.home();
      this.notice.set(this.message(error));
    }
  }

  openNew() {
    const entries = this.providers();
    this.author ||= entries[0]?.[0] ?? '';
    this.reviewer ||= entries[1]?.[0] ?? this.author;
    this.copyedit ||= this.workspace().stealth ? 'stealth' : 'light';
    this.formError.set('');
    this.newDialog().nativeElement.showModal();
  }

  closeNew() {
    if (!this.busy()) this.newDialog().nativeElement.close();
  }

  attach(event: Event, role: FileRole) {
    const input = event.target as HTMLInputElement;
    const additions = Array.from(input.files ?? []);
    input.value = '';
    if (this.files.length + additions.length > 5 || additions.some((file) => file.size > 8 * 1024 * 1024)) {
      this.formError.set('Choose up to five files, with a maximum of 8 MB each.');
      return;
    }
    this.formError.set('');
    this.files = [...this.files, ...additions.map((file) => ({ file, role }))];
  }

  async submit(sample = false) {
    if (this.busy()) return;
    const form = new FormData();
    if (sample) {
      form.set('sample', '1');
    } else {
      const fields = { title: this.title, kind: this.kind, instructions: this.instructions,
        author: this.author, reviewer: this.reviewer, copyedit: this.kind === 'report' ? this.copyedit : 'none' };
      Object.entries(fields).forEach(([key, value]) => form.set(key, value));
      for (const entry of this.files) form.append(entry.role, entry.file);
    }
    const task = await this.mutate('/api/tasks/', form, !sample);
    if (task) {
      this.page.set('tasks');
      this.tab.set('workflow');
      this.comment = '';
      if (!sample) {
        this.title = this.instructions = '';
        this.files = [];
        this.newDialog().nativeElement.close();
      }
    }
  }

  async retry(task: TaskDetail) {
    if (await this.mutate(`/api/tasks/${task.id}/retry/`, new FormData())) this.tab.set('workflow');
  }

  async revise(task: TaskDetail) {
    const form = new FormData();
    form.set('number', String(task.number));
    form.set('feedback', this.comment);
    if (await this.mutate(`/api/tasks/${task.id}/feedback/`, form)) {
      this.comment = '';
      this.tab.set('workflow');
    }
  }

  private async mutate(url: string, data: FormData, form = false) {
    if (this.busy()) return null;
    this.busy.set(true);
    this.notice.set('');
    this.formError.set('');
    try {
      const task = await firstValueFrom(this.http.post<TaskDetail>(url, data));
      this.selectedId.set(task.id);
      this.selected.set(task);
      this.tasks.update((items) => {
        const existing = items.some((item) => item.id === task.id);
        return existing ? items.map((item) => item.id === task.id ? task : item) : [task, ...items];
      });
      return task;
    } catch (error) {
      (form ? this.formError : this.notice).set(this.message(error));
      return null;
    } finally {
      this.busy.set(false);
    }
  }

  active(task: Task) { return task.status === 'queued' || task.status === 'running'; }

  provider(id: string) {
    return ({ openai: 'OpenAI', anthropic: 'Claude', sample: 'Scripted sample' } as Record<string, string>)[id] ?? id;
  }

  exportUrl(id: string, number: number, format: string) {
    return `/api/tasks/${id}/download/${number}/${format}/`;
  }

  private message(error: unknown) {
    if (error instanceof HttpErrorResponse && typeof error.error?.error === 'string') return error.error.error;
    if (error instanceof HttpErrorResponse && error.status === 403) return 'The workspace session expired. Reload the page and try again.';
    return 'The workspace could not reach the API. Verify that Django is running.';
  }
}
