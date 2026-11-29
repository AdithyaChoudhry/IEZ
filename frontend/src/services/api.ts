/**
 * Axios API client with authentication interceptors.
 */
import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';
import type { TokenResponse } from '@/types';
import { getCurrentProject } from './projectContext';
import { uploadProgress } from './uploadProgress';
import { isWork, pollKey, processing } from './processing';

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api';

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Generators whose output is registered in the project document registry.
const REGISTERED_GENERATE_URLS = [
  '/instrument-list/generate',
  '/io-list/generate',
  '/cable-schedule/generate',
  '/loop-wiring/generate',
  '/process-data/generate',
];

type Tracked = InternalAxiosRequestConfig & { progressId?: string; operationId?: string; _retry?: boolean };

const carriesFile = (data: unknown) => data instanceof FormData && Array.from(data.values()).some((v) => v instanceof Blob);

// Progress bar: a request that sends a file reports the bytes sent; a job the page keeps polling stays visible.
function trackProgress(config: Tracked) {
  if (!carriesFile(config.data)) return;
  const id = uploadProgress.start();
  const own = config.onUploadProgress;
  config.progressId = id;
  config.onUploadProgress = (e) => { uploadProgress.sent(id, e.loaded, e.total); own?.(e); };
}

function settleProgress(config: Tracked | undefined, data?: unknown) {
  if (!config) return;
  if (config.progressId) uploadProgress.finish(config.progressId);
  const url = config.url || '';
  if (config.method === 'get' && url.includes('/status/')) {
    if ((data as { status?: string } | undefined)?.status === 'processing') uploadProgress.job(url);
    else uploadProgress.finish(url);
  }
}

// iEZ Insights: which operations are running. It only observes requests and responses.
function trackOperation(config: Tracked) {
  const method = (config.method || '').toLowerCase();
  const url = config.url || '';
  const poll = pollKey(method, url);
  if (poll) { processing.polling(poll); return; }
  if (!isWork(method, url)) return;
  // a request retried after a token refresh continues the same operation
  const id = config.operationId || processing.begin(url, window.location.pathname);
  config.operationId = id;
  const own = config.onUploadProgress;
  config.onUploadProgress = (e) => { processing.upload(id, e.loaded, e.total); own?.(e); };
}

function settleOperation(config: Tracked | undefined, outcome: { data?: unknown; error?: AxiosError }) {
  if (!config) return;
  const method = (config.method || '').toLowerCase();
  const poll = pollKey(method, config.url || '');
  const { error } = outcome;
  if (poll) {
    if (error) processing.pollFailed(poll, error.response?.status, axios.isCancel(error));
    else processing.polled(poll, outcome.data);
  } else if (config.operationId) {
    if (error) processing.end(config.operationId);
    else processing.answered(config.operationId, config.url || '', outcome.data);
  }
}

// Request interceptor to add auth token
api.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const token = localStorage.getItem('access_token');
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    // Let browser set Content-Type automatically for FormData (includes multipart boundary)
    if (config.data instanceof FormData) {
      delete config.headers['Content-Type'];
      // Register generator output in the selected project's document registry.
      if (REGISTERED_GENERATE_URLS.some((u) => (config.url || '').endsWith(u)) && !config.data.has('project_id')) {
        const projectId = getCurrentProject();
        if (projectId) config.data.append('project_id', projectId);
      }
    }
    trackProgress(config);
    trackOperation(config);
    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor to handle token refresh
api.interceptors.response.use(
  (response) => {
    settleProgress(response.config, response.data);
    settleOperation(response.config, { data: response.data });
    return response;
  },
  async (error: AxiosError) => {
    settleProgress(error.config);
    const originalRequest = error.config as Tracked;
    // an expired sign-in is retried below: the operation is not over yet
    const retrying = error.response?.status === 401 && originalRequest && !originalRequest._retry;
    if (!retrying) settleOperation(error.config, { error });

    // If error is 401 and we haven't tried to refresh yet
    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true;

      try {
        const refreshToken = localStorage.getItem('refresh_token');
        if (!refreshToken) {
          throw new Error('No refresh token');
        }

        // Try to refresh the token
        const response = await axios.post<TokenResponse>(`${API_BASE_URL}/auth/refresh`, {
          refresh_token: refreshToken,
        });

        const { access_token, refresh_token } = response.data;
        
        // Store new tokens
        localStorage.setItem('access_token', access_token);
        localStorage.setItem('refresh_token', refresh_token);

        // Retry original request with new token
        if (originalRequest.headers) {
          originalRequest.headers.Authorization = `Bearer ${access_token}`;
        }
        return api(originalRequest);
      } catch (refreshError) {
        // Refresh failed, clear tokens and redirect to login
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        window.location.href = '/login';
        settleOperation(originalRequest, { error });
        return Promise.reject(refreshError);
      }
    }

    return Promise.reject(error);
  }
);

export default api;
