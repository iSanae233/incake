export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    readonly body: unknown = null,
  ) {
    super(detail)
  }
}

export function publicErrorMessage(failure: unknown, fallback: string): string {
  return failure instanceof ApiError && typeof failure.detail === 'string' && failure.detail.trim() ? failure.detail : fallback
}
