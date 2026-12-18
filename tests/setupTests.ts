import Enzyme from "enzyme";
import Adapter from "@cfaester/enzyme-adapter-react-18";
import '@testing-library/jest-dom';
import { enableFetchMocks } from "jest-fetch-mock";
import { TextDecoder, TextEncoder } from "util";

Enzyme.configure({ adapter: new Adapter() });

enableFetchMocks();

// jsdom does not provide these, but react-router v7 needs them at import time.
Object.assign(global, { TextDecoder, TextEncoder });
