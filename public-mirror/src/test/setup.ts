// Shared Vitest setup: DOM matchers for component tests, and a jsdom-friendly
// console guard so expected React error-boundary noise stays readable.
import '@testing-library/jest-dom/vitest';

// বাংলা মন্তব্য: pdfjs-dist (legacy build) runtime-এ Promise.withResolvers ব্যবহার করে — এটি
// Node 22+ / আধুনিক ব্রাউজারে আছে, Node 20 টেস্ট পরিবেশে নেই। Production কোডে নয়, শুধু
// টেস্ট setup-এ guarded polyfill (থাকলে স্পর্শ করে না)।
const promiseCtor = Promise as unknown as {
  withResolvers?: <T>() => { promise: Promise<T>; resolve: (value: T) => void; reject: (reason?: unknown) => void };
};
if (typeof promiseCtor.withResolvers !== 'function') {
  promiseCtor.withResolvers = function withResolvers<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
      resolve = res;
      reject = rej;
    });
    return { promise, resolve, reject };
  };
}
