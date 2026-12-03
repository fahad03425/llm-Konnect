// Use the same backend in development and in the packaged desktop app.
export const API_BASE = 'http://127.0.0.1:8760';

export async function apiFetch(input: string, options: RequestInit = {}): Promise<Response> {
    const url = input.startsWith('/api') ? `${API_BASE}${input}` : input;
    const timeout = AbortSignal.timeout(options.method && options.method !== 'GET' ? 600_000 : 60_000);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
    try {
        return await fetch(url, { ...options, signal });
    } catch (error) {
        if (options.signal?.aborted) throw error;
        if (timeout.aborted) throw new Error('The local backend took too long to respond. Please retry.');
        throw new Error('Cannot reach the local backend on port 8760. Make sure the backend is running.');
    }
}
